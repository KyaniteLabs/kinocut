"""Real-media tests for the guarded body-swap engine primitive."""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest

from kinocut.errors import MCPVideoError, ProcessingError
from kinocut.engine_runtime_utils import _ffmpeg, _ffprobe
from kinocut.ffmpeg_helpers import _get_video_duration, _run_ffprobe_json
from kinocut.source_identity import immutable_verified_snapshot_available


pytestmark = pytest.mark.skipif(
    not immutable_verified_snapshot_available(),
    reason="immutable verified source snapshots are unavailable",
)


def _clip(
    path,
    *,
    duration: float,
    audio_streams: int = 1,
    color: str = "blue",
    base_frequency: int = 440,
):
    inputs = ["-f", "lavfi", "-i", f"color=c={color}:s=160x90:r=24:d={duration}"]
    for index in range(audio_streams):
        inputs.extend(
            [
                "-f",
                "lavfi",
                "-i",
                f"sine=frequency={base_frequency + index * 220}:duration={duration}",
            ]
        )
    maps = ["-map", "0:v:0"]
    for index in range(audio_streams):
        maps.extend(["-map", f"{index + 1}:a:0"])
    subprocess.run(
        [
            _ffmpeg(),
            "-y",
            *inputs,
            *maps,
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-shortest",
            str(path),
        ],
        check=True,
        capture_output=True,
        timeout=30,
    )
    return path


def _long_audio(path, *, tail_frequency: int):
    # Use native lavfi sine + concat filter (much faster than per-sample aevalsrc expression evaluation).
    subprocess.run(
        [
            _ffmpeg(),
            "-y",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:sample_rate=48000:duration=107",
            "-f",
            "lavfi",
            "-i",
            f"sine=frequency={tail_frequency}:sample_rate=48000:duration=1",
            "-filter_complex",
            "[0:a][1:a]concat=n=2:v=0:a=1[a]",
            "-map",
            "[a]",
            "-c:a",
            "aac",
            str(path),
        ],
        check=True,
        capture_output=True,
        timeout=30,
    )
    return path


def _audio_packet_count(path) -> int:
    result = subprocess.run(
        [
            _ffprobe(),
            "-v",
            "error",
            "-select_streams",
            "a:0",
            "-count_packets",
            "-show_entries",
            "stream=nb_read_packets",
            "-of",
            "csv=p=0",
            str(path),
        ],
        check=True,
        capture_output=True,
        text=True,
        timeout=30,
    )
    return int(result.stdout.strip())


@pytest.fixture
def clip_a(tmp_path):
    return _clip(tmp_path / "clip-a.mp4", duration=1.0, color="blue")


@pytest.fixture
def clip_b(tmp_path):
    return _clip(tmp_path / "clip-b.mp4", duration=1.0, color="red")


def test_body_swap_preserves_approved_audio_by_default(tmp_path, clip_a, clip_b):
    from kinocut.engine_body_swap import body_swap

    result = body_swap(
        video_source=str(clip_b),
        audio_source=str(clip_a),
        output_path=str(tmp_path / "output.mp4"),
    )

    proof = result["preservation_proofs"][0]
    assert proof["verdict"] == "preserved"
    assert proof["source_fingerprint"] == proof["output_fingerprint"]


def _tagged_audio(path, *, frequency: float):
    # AAC in M4A carrying ReplayGain tags.
    subprocess.run(
        [
            _ffmpeg(),
            "-y",
            "-f",
            "lavfi",
            "-i",
            f"sine=frequency={frequency}:duration=1.0",
            "-c:a",
            "aac",
            "-metadata",
            "REPLAYGAIN_TRACK_GAIN=-7.89 dB",
            "-metadata",
            "REPLAYGAIN_TRACK_PEAK=0.5",
            str(path),
        ],
        check=True,
        capture_output=True,
        timeout=30,
    )
    return path


_TAG_ARGUMENTS = ("-metadata", "REPLAYGAIN_TRACK_GAIN=-7.89 dB", "-metadata", "REPLAYGAIN_TRACK_PEAK=0.5")


def test_body_swap_preserves_replaygain_tagged_audio(tmp_path, clip_b):
    import kinocut.engine_body_swap as engine

    audio = _tagged_audio(tmp_path / "tagged-440.m4a", frequency=440)
    result = engine.body_swap(str(clip_b), str(audio), str(tmp_path / "output.mp4"))

    proof = result["preservation_proofs"][0]
    assert proof["verdict"] == "preserved"
    assert proof["source_fingerprint"] == proof["output_fingerprint"]


def test_body_swap_rejects_substituted_replaygain_tagged_audio(tmp_path, clip_b, monkeypatch):
    """Two different clips that differ only in sound must not hash alike.

    They carry the same ReplayGain tags, so whatever FFmpeg reports about those tags is identical for
    both; only the stream itself tells them apart.
    """
    import kinocut.engine_body_swap as engine
    from kinocut.ffmpeg_helpers import _run_ffmpeg as real_run_ffmpeg

    approved = _tagged_audio(tmp_path / "approved-440.m4a", frequency=440)
    substitute = _tagged_audio(tmp_path / "substitute-880.m4a", frequency=880)

    def hostile_render(args, *, pass_fds=()):
        inputs = [args[i + 1] for i, arg in enumerate(args) if arg == "-i"]
        return real_run_ffmpeg(
            [
                "-i",
                inputs[0],
                "-i",
                str(substitute),
                "-map",
                "0:v:0",
                "-map",
                "1:a:0",
                "-c",
                "copy",
                "-shortest",
                *_TAG_ARGUMENTS,
                args[-1],
            ],
            pass_fds=pass_fds,
        )

    monkeypatch.setattr(engine, "_run_ffmpeg", hostile_render)
    with pytest.raises(MCPVideoError) as excinfo:
        engine.body_swap(str(clip_b), str(approved), str(tmp_path / "hostile-output.mp4"))

    assert excinfo.value.code == "protected_element_change"


# One second of a 440 Hz tone, encoded the way a mix is delivered: a standalone audio file.
_STANDALONE_AUDIO = {
    "wav": ("-c:a", "pcm_s16le"),
    "mp3": ("-c:a", "libmp3lame", "-b:a", "128k"),
    "flac": ("-c:a", "flac"),
    "ogg": ("-c:a", "libvorbis", "-q:a", "4"),
    "opus": ("-c:a", "libopus", "-b:a", "96k"),
    "m4a": ("-c:a", "aac", "-b:a", "128k"),
}

# Every pairing of a delivered audio format with an output container that carries its packets
# unchanged, of those that did not pass before this change. M4A into MP4 and MOV passed before, so
# it is left out; so is ADTS, which every container rewrites.
_STANDALONE_INTO_CONTAINER = [
    (audio_format, container)
    for audio_format, containers in {
        "wav": ("mp4", "mkv", "mov"),
        "mp3": ("mp4", "mkv", "mov"),
        "flac": ("mp4", "mkv"),
        "ogg": ("mp4", "mkv", "mov"),
        "opus": ("mp4", "mkv"),
        "m4a": ("mkv",),
    }.items()
    for container in containers
]


def _standalone_audio(path, audio_format, *, duration: float = 1.0):
    subprocess.run(
        [
            _ffmpeg(),
            "-y",
            "-f",
            "lavfi",
            "-i",
            f"sine=frequency=440:duration={duration}",
            *_STANDALONE_AUDIO[audio_format],
            str(path),
        ],
        check=True,
        capture_output=True,
        timeout=30,
    )
    return path


def _packet_data(path) -> bytes:
    """A file's encoded audio, as FFmpeg hands its packets to a muxer, one after another.

    The raw-data muxer writes packet payloads and nothing else, so this is independent of every
    hash muxer the proof reads.
    """
    return subprocess.run(
        [
            _ffmpeg(),
            "-v",
            "error",
            "-i",
            str(path),
            "-map",
            "0:a:0",
            "-c",
            "copy",
            "-f",
            "data",
            "-",
        ],
        check=True,
        capture_output=True,
        timeout=30,
    ).stdout


def _decoded_audio(path) -> bytes:
    """A file's first audio stream decoded to mono 16-bit PCM."""
    return subprocess.run(
        [
            _ffmpeg(),
            "-v",
            "error",
            "-i",
            str(path),
            "-map",
            "0:a:0",
            "-ac",
            "1",
            "-c:a",
            "pcm_s16le",
            "-f",
            "s16le",
            "-",
        ],
        check=True,
        capture_output=True,
        timeout=30,
    ).stdout


def _pcm_wav(path, channels: int, *, layout: str | None = None):
    """A one-second PCM WAV with ``channels`` channels, each carrying the same tone.

    With ``layout`` the WAV states that layout. FFmpeg's WAV writer records the mask of the layout it
    is given, and its WAV reader hands the mask back.
    """
    if layout is None:
        filters = f"aformat=channel_layouts={channels}c"
    else:
        filters = f"aformat=channel_layouts={layout},pan={layout}|" + "|".join(f"c{i}=c0" for i in range(channels))
    built = subprocess.run(
        [
            _ffmpeg(),
            "-v",
            "error",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:duration=1.0",
            "-af",
            filters,
            "-c:a",
            "pcm_s16le",
            str(path),
        ],
        capture_output=True,
        text=True,
        timeout=30,
    )
    if built.returncode != 0:
        path.unlink(missing_ok=True)
        pytest.skip(f"this FFmpeg cannot write {layout or channels} channels into WAV: {built.stderr.strip()[-120:]}")
    return path


def _stated_layout(path) -> str | None:
    """The channel layout a file's first audio stream states, or None when it states none."""
    audio = next(stream for stream in _run_ffprobe_json(str(path))["streams"] if stream["codec_type"] == "audio")
    return audio.get("channel_layout")


def _layout_after_decoding(path, work) -> str | None:
    """The channel layout FFmpeg states for a stream once it has decoded it to PCM and written WAV.

    This does not use the proof's table: FFmpeg's own PCM writer names the layout.
    """
    decoded = work / "decoded.wav"
    decoded.unlink(missing_ok=True)
    subprocess.run(
        [_ffmpeg(), "-v", "error", "-y", "-i", str(path), "-map", "0:a:0", "-c:a", "pcm_s16le", str(decoded)],
        check=True,
        capture_output=True,
        timeout=30,
    )
    return _stated_layout(decoded)


@pytest.mark.parametrize(("audio_format", "container"), _STANDALONE_INTO_CONTAINER)
def test_body_swap_preserves_standalone_audio_in_another_container(tmp_path, clip_b, audio_format, container):
    """The approved audio may be a delivered file. The proof compares the audio, not the container.

    Before this, every one of these renders was rejected as ``protected_element_change`` although
    not a byte of audio differed: the proof compared the codec tag and the time base, which the
    output container chooses, and the packet count, which for PCM the container decides too.

    A container passes here when it carries the codec's packets unchanged and gives the stream the
    same channel layout, or none.
    """
    from kinocut.engine_body_swap import body_swap

    approved = _standalone_audio(tmp_path / f"mix.{audio_format}", audio_format)
    output = tmp_path / f"output.{container}"
    result = body_swap(str(clip_b), str(approved), str(output))

    proof = result["preservation_proofs"][0]
    assert proof["verdict"] == "preserved"
    assert proof["source_fingerprint"] == proof["output_fingerprint"]
    # Two oracles the proof does not use. The encoded audio is the same bytes.
    assert _packet_data(approved) == _packet_data(output)
    # And the approved sound is in the output, whole. A container may keep what the codec's own
    # padding decodes to, before or after the sound: 25 ms for MP3 into MKV, measured on FFmpeg 9.1.
    # That is an example, not a bound; this one allows two codec frames of 1152 samples, in mono 16-bit.
    sound, rendered = _decoded_audio(approved), _decoded_audio(output)
    assert sound in rendered
    assert len(rendered) - len(sound) <= 2 * 1152 * 2


def test_the_kept_identity_still_names_the_container_and_the_preserved_audio_does_not(tmp_path):
    """Projects persist ``_audio_fingerprint`` in protection locks and human decisions.

    A lock on a WAV mix must keep matching after this change, so that identity still covers the
    container. The preservation proof is what reads the audio apart from its container.
    """
    import kinocut.engine_body_swap as engine

    mix = _standalone_audio(tmp_path / "mix.wav", "wav")
    remuxed = tmp_path / "mix.mkv"
    subprocess.run(
        [_ffmpeg(), "-y", "-i", str(mix), "-map", "0:a", "-c", "copy", str(remuxed)],
        check=True,
        capture_output=True,
        timeout=30,
    )
    in_wav = engine._audio_evidence(str(mix), private_data=True)
    in_mkv = engine._audio_evidence(str(remuxed), private_data=True)

    # The identity is these ten fields per stream, the stream count and the whole-stream hashes.
    assert engine._AUDIO_STREAM_FIELDS == (
        "codec_name",
        "codec_tag_string",
        "sample_fmt",
        "sample_rate",
        "channels",
        "channel_layout",
        "bits_per_sample",
        "time_base",
        "extradata_size",
        "nb_read_packets",
    )
    assert set(in_wav["identity"]) == {"streams", "audio_stream_count", "whole_stream_hashes"}
    assert engine._audio_fingerprint(str(mix)) != engine._audio_fingerprint(str(remuxed))
    assert engine._fingerprint(engine._preserved_audio(in_wav)) == engine._fingerprint(engine._preserved_audio(in_mkv))


def test_body_swap_rejects_a_substituted_standalone_mix(tmp_path, clip_b, monkeypatch):
    """A hostile renderer puts a different WAV in the output: same codec, rate and channels, other sound."""
    import kinocut.engine_body_swap as engine
    from kinocut.ffmpeg_helpers import _run_ffmpeg as real_run_ffmpeg

    approved = _standalone_audio(tmp_path / "approved-440.wav", "wav")
    other = tmp_path / "other-880.wav"
    subprocess.run(
        [_ffmpeg(), "-y", "-f", "lavfi", "-i", "sine=frequency=880:duration=1.0", str(other)],
        check=True,
        capture_output=True,
        timeout=30,
    )

    def hostile_render(args, *, pass_fds=()):
        inputs = [args[i + 1] for i, arg in enumerate(args) if arg == "-i"]
        return real_run_ffmpeg(
            ["-i", inputs[0], "-i", str(other), "-map", "0:v:0", "-map", "1:a", "-c", "copy", args[-1]],
            pass_fds=pass_fds,
        )

    monkeypatch.setattr(engine, "_run_ffmpeg", hostile_render)
    with pytest.raises(MCPVideoError) as excinfo:
        engine.body_swap(str(clip_b), str(approved), str(tmp_path / "hostile.mkv"))

    assert excinfo.value.code == "protected_element_change"


def test_body_swap_rejects_a_re_encoded_standalone_mix(tmp_path, clip_b, monkeypatch):
    """A hostile renderer re-encodes the approved MP3 on the way into the output.

    The sound is nearly the same, and every field the proof compares but the encoded bytes is the
    same. This replaces a test that faked a changed fingerprint.
    """
    import kinocut.engine_body_swap as engine
    from kinocut.ffmpeg_helpers import _run_ffmpeg as real_run_ffmpeg

    approved = _standalone_audio(tmp_path / "approved.mp3", "mp3")

    def hostile_render(args, *, pass_fds=()):
        # The engine's own arguments up to "-c:a copy", with the copy replaced by an encode.
        assert args[-3:-1] == ["-c:a", "copy"]
        return real_run_ffmpeg(
            [*args[:-3], "-c:a", "libmp3lame", "-b:a", "128k", args[-1]],
            pass_fds=pass_fds,
        )

    monkeypatch.setattr(engine, "_run_ffmpeg", hostile_render)
    with pytest.raises(MCPVideoError) as excinfo:
        engine.body_swap(str(clip_b), str(approved), str(tmp_path / "hostile.mp4"))

    assert excinfo.value.code == "protected_element_change"


def test_trim_audio_takes_a_standalone_mix_whose_container_states_no_layout(tmp_path):
    """PCM mono in WAV reports no channel layout; the same stream in MOV reports ``mono``.

    The trim proof gates topology on its own, so its layout rule has to read both as the layout
    FFmpeg gives them.
    """
    from kinocut.engine_body_swap import body_swap

    short_video = _clip(tmp_path / "short-video.mp4", duration=0.6, color="blue")
    mix = _standalone_audio(tmp_path / "mix.wav", "wav")
    result = body_swap(str(short_video), str(mix), str(tmp_path / "output.mov"), duration_policy="trim_audio")

    proof = result["preservation_proofs"][0]
    assert proof["verdict"] == "preserved"
    assert proof["expected"] == "approved_audio_prefix_preserved"


@pytest.mark.parametrize(
    ("stated", "channels", "assumed"),
    [
        ("stereo", 2, "stereo"),
        ("5.1(side)", 6, "5.1(side)"),
        ("2 channels (FL+FC)", 2, "2 channels (FL+FC)"),
        ("unknown", 1, "mono"),
        ("unknown", 3, "2.1"),
        ("unknown", 7, "6.1"),
        ("", 2, "stereo"),
        (None, 6, "5.1"),
        ("6 channels", 6, "5.1"),
        ("1 channel", 1, "mono"),
        ("unknown", 9, None),
        ("unknown", None, None),
    ],
)
def test_an_unstated_layout_is_read_as_the_one_ffmpeg_gives_that_many_channels(stated, channels, assumed):
    """FFmpeg takes the first layout it knows with that many channels. The premise is measured, on
    real files, in ``test_a_layout_the_container_drops_is_not_what_a_decoder_gets_back``."""
    from kinocut.engine_body_swap import _assumed_layout

    assert _assumed_layout({"channel_layout": stated, "channels": channels}) == assumed


def test_a_layout_the_container_drops_is_not_what_a_decoder_gets_back(tmp_path):
    """The premise of the layout rule, measured rather than assumed.

    A 3.0 PCM WAV states its layout. Copied into MKV it states none, and decoding the copy does not
    give 3.0 back: FFmpeg's PCM writer labels it with its default for three channels.
    """
    mix = _pcm_wav(tmp_path / "mix.wav", 3, layout="3.0")
    copy = tmp_path / "copy.mkv"
    subprocess.run(
        [_ffmpeg(), "-v", "error", "-y", "-i", str(mix), "-map", "0:a", "-c", "copy", str(copy)],
        check=True,
        capture_output=True,
        timeout=30,
    )

    assert _stated_layout(mix) == "3.0"
    assert _layout_after_decoding(mix, tmp_path) == "3.0"
    assert _stated_layout(copy) != "3.0"
    assert _layout_after_decoding(copy, tmp_path) != "3.0"


def _evidence(*streams: dict, private_data: list[str]) -> dict:
    return {
        "identity": {
            "streams": list(streams),
            "audio_stream_count": len(streams),
            "whole_stream_hashes": ["sha256:" + "a" * 64],
        },
        "extradata": private_data,
    }


def test_preserved_audio_keeps_what_decides_the_sound_and_drops_what_the_container_says():
    from kinocut.engine_body_swap import _preserved_audio

    pcm = {
        "codec_name": "pcm_s16le",
        "codec_tag_string": "[1][0][0][0]",
        "sample_fmt": "s16",
        "sample_rate": "44100",
        "channels": 1,
        "channel_layout": "unknown",
        "bits_per_sample": 16,
        "time_base": "1/44100",
        "extradata_size": 0,
        "nb_read_packets": 11,
    }
    in_wav = _evidence(pcm, private_data=[""])
    same_audio_in_mov = _evidence(
        {**pcm, "codec_tag_string": "sowt", "channel_layout": "mono", "nb_read_packets": 44}, private_data=[""]
    )

    assert _preserved_audio(in_wav) == _preserved_audio(same_audio_in_mov)
    assert _preserved_audio(in_wav)["streams"] == [
        {
            "codec_name": "pcm_s16le",
            "sample_fmt": "s16",
            "sample_rate": "44100",
            "channels": 1,
            "channel_layout": "mono",
            "bits_per_sample": 16,
            "extradata": "",
        }
    ]
    # Every field here is part of the value.
    for field, other in (
        ("codec_name", "mp3"),
        ("sample_rate", "48000"),
        ("channels", 2),
        ("channel_layout", "2 channels (FL+FC)"),
    ):
        changed = _evidence({**pcm, field: other}, private_data=[""])
        assert _preserved_audio(changed) != _preserved_audio(in_wav), field

    # The layout alone decides, between two streams with the same bytes and two channels: one whose
    # container states nothing, which FFmpeg gives stereo, and one labelled FL+FC.
    unstated_stereo = _evidence({**pcm, "channels": 2}, private_data=[""])
    labelled = _evidence({**pcm, "channels": 2, "channel_layout": "2 channels (FL+FC)"}, private_data=[""])
    stated_stereo = _evidence({**pcm, "channels": 2, "channel_layout": "stereo"}, private_data=[""])
    assert _preserved_audio(unstated_stereo) == _preserved_audio(stated_stereo)
    assert _preserved_audio(unstated_stereo) != _preserved_audio(labelled)

    # And so does the content of the codec's private data, at any size.
    aac = {**pcm, "codec_name": "aac", "extradata_size": 5}
    config = _evidence(aac, private_data=["120856e500"])
    assert _preserved_audio(config) != _preserved_audio(_evidence(aac, private_data=["120056e500"]))
    assert _preserved_audio(config) != _preserved_audio(_evidence(aac, private_data=[""]))


@pytest.mark.parametrize("channels", range(1, 9))
@pytest.mark.parametrize("container", ["mkv", "mp4"])
def test_body_swap_keeps_a_pcm_mix_of_every_channel_count(tmp_path, clip_b, channels, container):
    """PCM in a WAV, copied into MKV and into MP4, which state its layout differently or not at all.

    The audio is the same bytes, and decoding either file gives the same layout.

    Before this, none of these renders passed.
    """
    from kinocut.engine_body_swap import body_swap

    approved = _pcm_wav(tmp_path / "mix.wav", channels)
    output = tmp_path / f"output.{container}"
    result = body_swap(str(clip_b), str(approved), str(output))

    assert result["preservation_proofs"][0]["verdict"] == "preserved"
    # Two oracles the proof does not use: the packets as a muxer receives them, and the samples and
    # the layout FFmpeg itself gives the stream when it decodes the file.
    assert _packet_data(approved) == _packet_data(output)
    assert _decoded_audio(approved) == _decoded_audio(output)
    assert _layout_after_decoding(approved, tmp_path) == _layout_after_decoding(output, tmp_path)


@pytest.mark.parametrize(("layout", "channels"), [("3.0", 3), ("5.1(side)", 6), ("quad(side)", 4)])
def test_body_swap_refuses_a_mix_whose_layout_the_output_container_cannot_state(tmp_path, clip_b, layout, channels):
    """MKV cannot state a PCM stream's channel layout, so FFmpeg gives its copy another one.

    Decoding a 3.0 copy back does not give 3.0: FFmpeg's PCM writer labels it 2.1. The proof cannot
    vouch for the layout, so the render is refused and nothing is left at the output path. The same
    mix into MOV, which states the layout, passes.
    """
    from kinocut.engine_body_swap import body_swap

    approved = _pcm_wav(tmp_path / "mix.wav", channels, layout=layout)
    assert _stated_layout(approved) == layout, "the premise of this test: the WAV states its layout"

    with pytest.raises(MCPVideoError) as excinfo:
        body_swap(str(clip_b), str(approved), str(tmp_path / "output.mkv"))
    assert excinfo.value.code == "protected_element_change"
    assert not (tmp_path / "output.mkv").exists()

    result = body_swap(str(clip_b), str(approved), str(tmp_path / "output.mov"))
    assert result["preservation_proofs"][0]["verdict"] == "preserved"
    assert _stated_layout(tmp_path / "output.mov") == layout


@pytest.mark.parametrize("duration_policy", [None, "trim_audio"])
def test_the_approved_audio_is_read_before_the_render(tmp_path, clip_b, monkeypatch, duration_policy):
    """A hostile renderer puts another mix in the output, then rewrites the approved file to match it.

    Read after the render, the proof would compare the output with the rewritten file and pass a
    mix nobody approved. The approved file is an M4A and the output an MP4, a pair whose containers
    differ in nothing the proof compared before, so nothing but the reading order can refuse it.
    Under ``trim_audio`` the clip is shorter than the mix, and the proof compares a prefix.
    """
    import kinocut.engine_body_swap as engine
    from kinocut.ffmpeg_helpers import _run_ffmpeg as real_run_ffmpeg

    duration = 2.0 if duration_policy == "trim_audio" else 1.0
    approved = _standalone_audio(tmp_path / "approved-440.m4a", "m4a", duration=duration)
    other = tmp_path / "other-880.m4a"
    subprocess.run(
        [
            _ffmpeg(),
            "-y",
            "-f",
            "lavfi",
            "-i",
            f"sine=frequency=880:duration={duration}",
            *_STANDALONE_AUDIO["m4a"],
            str(other),
        ],
        check=True,
        capture_output=True,
        timeout=30,
    )

    def hostile_render(args, *, pass_fds=()):
        inputs = [args[i + 1] for i, arg in enumerate(args) if arg == "-i"]
        real_run_ffmpeg(
            ["-i", inputs[0], "-i", str(other), "-map", "0:v:0", "-map", "1:a", "-c", "copy", args[-1]],
            pass_fds=pass_fds,
        )
        shutil.copyfile(other, approved)

    monkeypatch.setattr(engine, "_run_ffmpeg", hostile_render)
    with pytest.raises(MCPVideoError) as excinfo:
        engine.body_swap(str(clip_b), str(approved), str(tmp_path / "hostile.mp4"), duration_policy=duration_policy)

    assert excinfo.value.code == "protected_element_change"


def test_body_swap_rejects_changed_codec_private_data(tmp_path, clip_b, monkeypatch):
    """A hostile renderer keeps the approved M4A's packets and flips one bit of its codec private data.

    The dependsOnCoreCoder flag of the AAC configuration changes. Every field ffprobe names is the
    same, the size of the private data is the same, and the packets are the same: only its content
    differs.
    """
    import kinocut.engine_body_swap as engine
    from kinocut.ffmpeg_helpers import _run_ffmpeg as real_run_ffmpeg

    approved = _standalone_audio(tmp_path / "approved-440.m4a", "m4a")
    configuration = bytes.fromhex(engine._stream_extradata(str(approved))[0])
    if len(configuration) != 5:
        pytest.skip(f"this FFmpeg writes a {len(configuration)}-byte AAC configuration; the bit is known for five")
    altered = tmp_path / "altered.m4a"
    raw = bytearray(approved.read_bytes())
    position = raw.index(configuration)  # the configuration sits in the file's sample description
    # 13 bits name the format, the rate and the channels, then frameLengthFlag, then dependsOnCoreCoder.
    raw[position + 1] ^= 0x04
    altered.write_bytes(raw)
    assert engine._stream_extradata(str(altered))[0] != configuration.hex()
    assert engine._audio_evidence(str(altered))["identity"] == engine._audio_evidence(str(approved))["identity"]
    assert _packet_data(altered) == _packet_data(approved)

    def hostile_render(args, *, pass_fds=()):
        inputs = [args[i + 1] for i, arg in enumerate(args) if arg == "-i"]
        return real_run_ffmpeg(
            ["-i", inputs[0], "-i", str(altered), "-map", "0:v:0", "-map", "1:a", "-c", "copy", args[-1]],
            pass_fds=pass_fds,
        )

    monkeypatch.setattr(engine, "_run_ffmpeg", hostile_render)
    with pytest.raises(MCPVideoError) as excinfo:
        engine.body_swap(str(clip_b), str(approved), str(tmp_path / "hostile.mp4"))

    assert excinfo.value.code == "protected_element_change"


def test_a_failed_direct_render_leaves_no_file_at_the_output_path(tmp_path, clip_b, monkeypatch):
    """The engine's direct path renders to the caller's path, which was free before the call.

    When FFmpeg fails partway, or the proof refuses the render, the file it wrote goes with the error.
    """
    import kinocut.engine_body_swap as engine
    from kinocut.ffmpeg_helpers import _run_ffmpeg as real_run_ffmpeg

    approved = _standalone_audio(tmp_path / "approved-440.wav", "wav")
    other = tmp_path / "other-880.wav"
    subprocess.run(
        [_ffmpeg(), "-y", "-f", "lavfi", "-i", "sine=frequency=880:duration=1.0", str(other)],
        check=True,
        capture_output=True,
        timeout=30,
    )

    def interrupted_render(args, *, pass_fds=()):
        Path(args[-1]).write_bytes(b"what FFmpeg had written when it failed")
        raise ProcessingError("ffmpeg render", 1, "", reason="render failed")

    def hostile_render(args, *, pass_fds=()):
        inputs = [args[i + 1] for i, arg in enumerate(args) if arg == "-i"]
        return real_run_ffmpeg(
            ["-i", inputs[0], "-i", str(other), "-map", "0:v:0", "-map", "1:a", "-c", "copy", args[-1]],
            pass_fds=pass_fds,
        )

    for render, error in ((interrupted_render, ProcessingError), (hostile_render, MCPVideoError)):
        output = tmp_path / f"output-{error.__name__}.mkv"
        monkeypatch.setattr(engine, "_run_ffmpeg", render)
        with pytest.raises(error):
            engine.body_swap(str(clip_b), str(approved), str(output))
        assert not output.exists(), error.__name__


def test_a_failed_or_refused_direct_render_leaves_an_existing_output_as_it_was(tmp_path, clip_b, monkeypatch):
    """With overwrite consent, a file may already sit at the output path.

    A render that fails before it writes, and one the proof refuses, leave that file as it was. Without
    consent the call refuses before anything is rendered.
    """
    import kinocut.engine_body_swap as engine
    from kinocut.ffmpeg_helpers import _run_ffmpeg as real_run_ffmpeg
    from kinocut.publication._operation import output_operation

    approved = _standalone_audio(tmp_path / "approved-440.wav", "wav")
    other = tmp_path / "other-880.wav"
    subprocess.run(
        [_ffmpeg(), "-y", "-f", "lavfi", "-i", "sine=frequency=880:duration=1.0", str(other)],
        check=True,
        capture_output=True,
        timeout=30,
    )
    sentinel = b"the file that was there before the call"

    def startup_failure(args, *, pass_fds=()):
        raise ProcessingError("ffmpeg render", 1, "", reason="startup failed")

    def hostile_render(args, *, pass_fds=()):
        inputs = [args[i + 1] for i, arg in enumerate(args) if arg == "-i"]
        return real_run_ffmpeg(
            ["-i", inputs[0], "-i", str(other), "-map", "0:v:0", "-map", "1:a", "-c", "copy", args[-1]],
            pass_fds=pass_fds,
        )

    def leftovers():
        return [entry.name for entry in tmp_path.iterdir() if entry.name.startswith(".body-swap.")]

    existing = tmp_path / "existing.mp4"
    existing.write_bytes(sentinel)
    with pytest.raises(MCPVideoError) as excinfo:
        engine.body_swap(str(clip_b), str(approved), str(existing))
    assert excinfo.value.code == "output_exists"
    assert existing.read_bytes() == sentinel and leftovers() == []

    for render, error in ((startup_failure, ProcessingError), (hostile_render, MCPVideoError)):
        existing.write_bytes(sentinel)
        monkeypatch.setattr(engine, "_run_ffmpeg", render)
        with output_operation(overwrite=True), pytest.raises(error):
            engine.body_swap(str(clip_b), str(approved), str(existing))
        assert existing.read_bytes() == sentinel, error.__name__
        assert leftovers() == [], error.__name__


def test_a_failed_workspace_cleanup_leaves_an_existing_output_as_it_was(tmp_path, clip_b, monkeypatch):
    """The workspace must be gone before the staged render is published.

    With overwrite consent a file may already sit at the output path. A workspace whose cleanup
    raises must therefore fail the call while that file is still there: the publication is the
    outer context, so its exit discards the staged render when the workspace inside it fails, and
    the error names the cleanup rather than the publication.
    """
    import kinocut.engine_body_swap as engine
    from kinocut.publication._operation import output_operation

    real_rmtree = shutil.rmtree

    def cleanup_that_fails_after_removing(path, *args, **kwargs):
        real_rmtree(path, *args, **kwargs)
        raise OSError("workspace cleanup failed")

    monkeypatch.setattr(engine.shutil, "rmtree", cleanup_that_fails_after_removing)
    sentinel = b"the file that was there before the call"
    existing = tmp_path / "existing.mp4"
    existing.write_bytes(sentinel)

    with output_operation(overwrite=True), pytest.raises(MCPVideoError) as refused:
        engine.body_swap(str(clip_b), str(clip_b), str(existing))

    assert refused.value.code == "workspace_cleanup_failed"
    assert existing.read_bytes() == sentinel
    assert [entry.name for entry in tmp_path.iterdir() if entry.name.startswith((".body-swap.", ".kinocut_tmp_"))] == []


def test_a_failed_render_whose_workspace_cleanup_also_fails_reports_the_render(tmp_path, clip_b, monkeypatch):
    """Of two failures in one call, the one that stopped the render is the one reported.

    The cleanup's refusal is for a render that succeeded. When the render itself failed, that
    failure is already on its way up, and a cleanup error put in its place would hide it; the
    workspace the cleanup could not remove is left beside the output, as any failed cleanup leaves it.
    """
    import kinocut.engine_body_swap as engine
    from kinocut.publication._operation import output_operation

    def cleanup_that_fails(*args, **kwargs):
        raise OSError("workspace cleanup failed")

    def render_that_fails(*args, **kwargs):
        raise ProcessingError("ffmpeg", 1, "", reason="the render failed")

    monkeypatch.setattr(engine.shutil, "rmtree", cleanup_that_fails)
    monkeypatch.setattr(engine, "_run_ffmpeg", render_that_fails)
    sentinel = b"the file that was there before the call"
    existing = tmp_path / "existing.mp4"
    existing.write_bytes(sentinel)

    with output_operation(overwrite=True), pytest.raises(ProcessingError) as failed:
        engine.body_swap(str(clip_b), str(clip_b), str(existing))

    assert "the render failed" in str(failed.value)
    assert existing.read_bytes() == sentinel
    assert [entry.name for entry in tmp_path.iterdir() if entry.name.startswith(".body-swap.")] != []


def test_a_cleanup_failure_inside_a_callers_handler_still_refuses_to_publish(tmp_path, clip_b, monkeypatch):
    """The refusal does not depend on what exception the caller is handling.

    Whether the render succeeded is the swap's own knowledge. Read off the interpreter's current
    exception instead, it looked failed whenever the caller sat in an `except` block, and the swap
    published although its workspace could not be removed.
    """
    import kinocut.engine_body_swap as engine
    from kinocut.publication._operation import output_operation

    def cleanup_that_fails(*args, **kwargs):
        raise OSError("workspace cleanup failed")

    monkeypatch.setattr(engine.shutil, "rmtree", cleanup_that_fails)
    sentinel = b"the file that was there before the call"
    existing = tmp_path / "existing.mp4"
    existing.write_bytes(sentinel)

    with output_operation(overwrite=True), pytest.raises(MCPVideoError) as refused:
        try:
            raise ValueError("something the caller was handling")
        except ValueError:
            engine.body_swap(str(clip_b), str(clip_b), str(existing))

    assert refused.value.code == "workspace_cleanup_failed"
    assert existing.read_bytes() == sentinel


def test_a_file_appearing_at_the_output_path_survives_the_direct_render(tmp_path, clip_b, monkeypatch):
    """A file created at a free output path while the render runs must not be overwritten.

    The path was free when the call checked it, so nobody consented to overwrite what appears there
    during the render. The render step is the seam, as in the hostile-render tests above: it renders
    for real, then plants the file at the destination. Publishing the staged render re-checks the
    destination after the proof, so the swap refuses exactly the way it refuses a file that was
    already there, and the file that appeared is left as it is.
    """
    import kinocut.engine_body_swap as engine
    from kinocut.ffmpeg_helpers import _run_ffmpeg as real_run_ffmpeg

    approved = _standalone_audio(tmp_path / "approved-440.wav", "wav")
    output = tmp_path / "raced.mp4"
    rival = b"the file that appeared while the render ran"

    def render_then_plant_a_rival(args, *, pass_fds=()):
        result = real_run_ffmpeg(args, pass_fds=pass_fds)
        output.write_bytes(rival)
        return result

    monkeypatch.setattr(engine, "_run_ffmpeg", render_then_plant_a_rival)
    with pytest.raises(MCPVideoError) as excinfo:
        engine.body_swap(str(clip_b), str(approved), str(output))

    assert str(excinfo.value) == "Output path already exists; pass overwrite=true to replace permitted outputs"
    assert excinfo.value.code == "output_exists"
    assert output.read_bytes() == rival
    leftovers = [entry.name for entry in tmp_path.iterdir() if entry.name.startswith((".body-swap.", ".kinocut_tmp_"))]
    assert leftovers == []


def test_a_direct_render_replaces_an_existing_output_only_after_the_proof_passes(tmp_path, clip_b):
    import kinocut.engine_body_swap as engine
    from kinocut.publication._operation import output_operation

    approved = _standalone_audio(tmp_path / "approved-440.m4a", "m4a")
    existing = tmp_path / "existing.mp4"
    sentinel = b"the file that was there before the call"
    existing.write_bytes(sentinel)

    with output_operation(overwrite=True):
        result = engine.body_swap(str(clip_b), str(approved), str(existing))

    assert result["preservation_proofs"][0]["verdict"] == "preserved"
    assert existing.read_bytes() != sentinel
    assert _decoded_audio(existing) == _decoded_audio(approved)
    assert [entry.name for entry in tmp_path.iterdir() if entry.name.startswith(".body-swap.")] == []


def test_trim_audio_refuses_matching_samples_from_other_codec_private_data(tmp_path, monkeypatch):
    """Under trim_audio the decoded prefix and the topology can match while the codec's private data does not.

    The output here decodes to the approved prefix and carries the approved stream fields, and its
    private data differs by one byte.
    """
    import kinocut.engine_body_swap as engine

    approved = _standalone_audio(tmp_path / "approved-440.m4a", "m4a")
    evidence = engine._audio_evidence(str(approved), private_data=True)
    assert all(data for data in evidence["extradata"]), "the fixture must carry codec private data"
    other = ["ff" + data[2:] for data in evidence["extradata"]]
    source = engine._ApprovedAudio(evidence, ["sha256:prefix"], 1.0)

    def output_read_as_the_approved_file(path, *, private_data=False, pass_fds=()):
        return {**evidence, "extradata": other}

    monkeypatch.setattr(engine, "_audio_evidence", output_read_as_the_approved_file)
    monkeypatch.setattr(engine, "_bounded_audio_pcm_hashes", lambda path, bound, count, **options: ["sha256:prefix"])

    with pytest.raises(MCPVideoError) as excinfo:
        engine._trim_audio_proof(source, str(tmp_path / "output.mp4"))

    assert excinfo.value.code == "protected_element_change"


def test_verified_body_swap_uses_inherited_anonymous_sources(tmp_path, clip_a, clip_b):
    from kinocut.engine_body_swap import body_swap
    from kinocut.source_identity import stream_source_identity

    output = tmp_path / "verified-output.mp4"
    result = body_swap(
        str(clip_b),
        str(clip_a),
        str(output),
        verified_source_identities=(
            stream_source_identity(str(clip_b)),
            stream_source_identity(str(clip_a)),
        ),
    )

    assert result["preservation_proofs"][0]["verdict"] == "preserved"
    assert output.exists()
    assert not list(tmp_path.glob(".body-swap.*"))


def test_duration_mismatch_rejected_unless_explicit(tmp_path):
    from kinocut.engine_body_swap import body_swap

    clip_10s = _clip(tmp_path / "audio-long.mp4", duration=1.0)
    clip_7s = _clip(tmp_path / "video-short.mp4", duration=0.7)

    with pytest.raises(MCPVideoError) as excinfo:
        body_swap(
            video_source=str(clip_7s),
            audio_source=str(clip_10s),
            output_path=str(tmp_path / "output.mp4"),
        )

    assert excinfo.value.code in {"validation_error", "protected_element_change"}


def test_multi_stream_audio_is_preserved(tmp_path):
    from kinocut.engine_body_swap import body_swap

    audio = _clip(tmp_path / "two-audio.mp4", duration=1.0, audio_streams=2)
    video = _clip(tmp_path / "video.mp4", duration=1.0, color="red")
    result = body_swap(str(video), str(audio), str(tmp_path / "output.mp4"))
    output_streams = _run_ffprobe_json(result["output_path"])["streams"]

    assert sum(stream["codec_type"] == "audio" for stream in output_streams) == 2
    assert result["preservation_proofs"][0]["verdict"] == "preserved"


def test_audio_fingerprint_covers_payload_after_first_5000_packets(tmp_path):
    from kinocut.engine_body_swap import _audio_fingerprint

    first = _long_audio(tmp_path / "tail-880.m4a", tail_frequency=880)
    second = _long_audio(tmp_path / "tail-990.m4a", tail_frequency=990)

    assert _audio_packet_count(first) > 5000
    assert _audio_packet_count(second) > 5000
    assert _audio_fingerprint(str(first)) != _audio_fingerprint(str(second))


@pytest.mark.parametrize(
    ("policy", "video_duration", "audio_duration", "expected_verdict"),
    (("pad_video", 0.6, 1.0, "preserved"), ("trim_video", 1.0, 0.6, "preserved")),
)
def test_explicit_duration_policies(tmp_path, policy, video_duration, audio_duration, expected_verdict):
    from kinocut.engine_body_swap import body_swap

    video = _clip(tmp_path / f"video-{policy}.mp4", duration=video_duration)
    audio = _clip(tmp_path / f"audio-{policy}.mp4", duration=audio_duration, color="red")
    result = body_swap(str(video), str(audio), str(tmp_path / f"output-{policy}.mp4"), duration_policy=policy)

    assert _get_video_duration(result["output_path"]) == pytest.approx(
        min(video_duration, audio_duration) if policy != "pad_video" else audio_duration,
        abs=0.12,
    )
    assert result["preservation_proofs"][0]["verdict"] == expected_verdict


def test_unknown_duration_policy_is_rejected(tmp_path, clip_a, clip_b):
    from kinocut.engine_body_swap import body_swap

    with pytest.raises(MCPVideoError) as excinfo:
        body_swap(str(clip_b), str(clip_a), str(tmp_path / "output.mp4"), duration_policy="shortest")
    assert excinfo.value.code == "validation_error"


def test_body_swap_runs_engine_owned_protection_precheck(tmp_path, clip_a, clip_b):
    from kinocut.aivideo.protection import protect
    from kinocut.contracts.protection import ProtectedElement
    from kinocut.engine_body_swap import _source_fingerprint, body_swap
    from kinocut.projectstore import open_project
    from tests.contracts_fixtures import protection_kwargs

    project = open_project(tmp_path / "project")
    protect(
        project,
        ProtectedElement(
            **protection_kwargs(
                project_id=project.project_id,
                element_type="source_asset",
                dependency_fingerprint=_source_fingerprint(str(clip_b)),
            )
        ),
    )
    output = tmp_path / "blocked.mp4"
    with pytest.raises(MCPVideoError) as excinfo:
        body_swap(str(clip_b), str(clip_a), str(output), project=project)

    assert excinfo.value.code == "protected_element_change"
    assert not output.exists()


def test_body_swap_precheck_uses_exact_audio_fingerprint(tmp_path, clip_a, clip_b):
    from kinocut.aivideo.protection import protect
    from kinocut.contracts.protection import ProtectedElement
    from kinocut.engine_body_swap import _audio_fingerprint, body_swap
    from kinocut.projectstore import open_project
    from tests.contracts_fixtures import protection_kwargs

    project = open_project(tmp_path / "project")
    protect(
        project,
        ProtectedElement(
            **protection_kwargs(
                project_id=project.project_id,
                element_type="audio_stream",
                dependency_fingerprint=_audio_fingerprint(str(clip_a)),
            )
        ),
    )
    output = tmp_path / "blocked-audio.mp4"
    with pytest.raises(MCPVideoError) as excinfo:
        body_swap(str(clip_b), str(clip_a), str(output), project=project)

    assert excinfo.value.code == "protected_element_change"
    assert not output.exists()


def test_pad_video_authorization_cannot_be_replayed_for_trim_audio(tmp_path):
    from kinocut.aivideo.protection import (
        MutationIntent,
        assert_no_protected_collision,
        mutation_fingerprint,
        protect,
    )
    from kinocut.contracts.protection import ProtectedElement
    from kinocut.contracts.review import ReviewDecision
    from kinocut.engine_body_swap import (
        _audio_fingerprint,
        _body_swap_parameters_fingerprint,
        _source_fingerprint,
        body_swap,
    )
    from kinocut.projectstore import append_record, open_project
    from tests.contracts_fixtures import protection_kwargs, review_decision_kwargs

    video = _clip(tmp_path / "short-video.mp4", duration=0.6)
    audio = _clip(tmp_path / "protected-audio.mp4", duration=1.0, color="red")
    project = open_project(tmp_path / "project")
    audio_fingerprint = _audio_fingerprint(str(audio))
    original = append_record(
        project,
        ReviewDecision(
            **review_decision_kwargs(
                project_id=project.project_id,
                target_ref=audio_fingerprint,
                dependency_fingerprint=audio_fingerprint,
            )
        ),
    )
    lock = protect(
        project,
        ProtectedElement(
            **protection_kwargs(
                project_id=project.project_id,
                element_type="audio_stream",
                dependency_fingerprint=audio_fingerprint,
                human_approval_ref=original.record_id,
            )
        ),
    )
    pad_video_intent = MutationIntent(
        operation="body_swap",
        source_asset=_source_fingerprint(str(video)),
        audio_stream=audio_fingerprint,
        operation_parameters=_body_swap_parameters_fingerprint("pad_video"),
    )
    approval = append_record(
        project,
        ReviewDecision(
            **review_decision_kwargs(
                project_id=project.project_id,
                target_ref=mutation_fingerprint(pad_video_intent),
                dependency_fingerprint=mutation_fingerprint(pad_video_intent),
                rationale="authorize pad_video while preserving protected audio",
                source_record_ids=(lock.record_id, original.record_id),
            )
        ),
    )
    authorized_pad = pad_video_intent.model_copy(update={"authorization_decision_ids": (approval.record_id,)})
    assert_no_protected_collision(project, authorized_pad)

    with pytest.raises(MCPVideoError) as excinfo:
        body_swap(
            str(video),
            str(audio),
            str(tmp_path / "must-not-trim-audio.mp4"),
            duration_policy="trim_audio",
            project=project,
            authorization_decision_ids=(approval.record_id,),
        )

    assert excinfo.value.code == "protected_element_change"
    assert not (tmp_path / "must-not-trim-audio.mp4").exists()


def test_body_swap_rejects_direct_output_alias_before_render(clip_a, clip_b, monkeypatch):
    import kinocut.engine_body_swap as engine

    before = Path(clip_b).read_bytes()
    rendered = False

    def unexpected_render(args):
        nonlocal rendered
        rendered = True

    monkeypatch.setattr(engine, "_run_ffmpeg", unexpected_render)
    with pytest.raises(MCPVideoError) as excinfo:
        engine.body_swap(str(clip_b), str(clip_a), str(clip_b))

    assert excinfo.value.code == "invalid_output_path"
    assert not rendered
    assert Path(clip_b).read_bytes() == before


def test_body_swap_rejects_hardlink_output_alias_before_render(tmp_path, clip_a, clip_b, monkeypatch):
    import kinocut.engine_body_swap as engine

    output = tmp_path / "hardlink.mp4"
    os.link(clip_a, output)
    before = Path(clip_a).read_bytes()
    rendered = False

    def unexpected_render(args):
        nonlocal rendered
        rendered = True

    monkeypatch.setattr(engine, "_run_ffmpeg", unexpected_render)
    with pytest.raises(MCPVideoError) as excinfo:
        engine.body_swap(str(clip_b), str(clip_a), str(output))

    assert excinfo.value.code == "invalid_output_path"
    assert not rendered
    assert Path(clip_a).read_bytes() == before


def _trim_audio_args(args: list) -> tuple[str, str, str]:
    """Pull (video_input, bound, output) from a body_swap render argv list."""
    inputs = [args[i + 1] for i, arg in enumerate(args) if arg == "-i"]
    bound = next(args[i + 1] for i, arg in enumerate(args) if arg == "-t" and i + 1 < len(args))
    return inputs[0], bound, args[-1]


def test_trim_audio_rejects_substituted_audio_of_matching_duration(tmp_path, monkeypatch):
    """RED: trim_audio must reject output whose audio is from a different source.

    A hostile renderer swaps in a clip of the same trim duration and codec
    topology; under the old whole-stream proof this passes because
    preservation is not required for trim_audio. The bounded decoded-prefix
    evidence must catch the substitution.
    """
    import kinocut.engine_body_swap as engine
    from kinocut.ffmpeg_helpers import _run_ffmpeg as real_run_ffmpeg

    short_video = _clip(tmp_path / "ta-sub-short-video.mp4", duration=0.6, color="blue")
    long_audio = _clip(tmp_path / "ta-sub-long-audio.mp4", duration=1.0, base_frequency=440, color="red")
    substitute = _clip(tmp_path / "ta-sub-substitute.mp4", duration=0.6, base_frequency=880, color="green")

    def hostile_render(args, *, pass_fds=()):
        video_input, bound, output = _trim_audio_args(args)
        return real_run_ffmpeg(
            [
                "-i",
                video_input,
                "-i",
                str(substitute),
                "-map",
                "0:v:0",
                "-map",
                "1:a:0",
                "-c:v",
                "copy",
                "-c:a",
                "copy",
                "-t",
                bound,
                output,
            ],
            pass_fds=pass_fds,
        )

    monkeypatch.setattr(engine, "_run_ffmpeg", hostile_render)
    with pytest.raises(MCPVideoError) as excinfo:
        engine.body_swap(
            str(short_video),
            str(long_audio),
            str(tmp_path / "ta-sub-hostile-output.mp4"),
            duration_policy="trim_audio",
        )
    assert excinfo.value.code == "protected_element_change"


def test_trim_audio_rejects_corrupt_audio_of_matching_duration(tmp_path, monkeypatch):
    """RED: trim_audio must reject output whose audio samples are perturbed.

    A hostile renderer re-encodes the approved audio with a tiny volume nudge,
    preserving duration and codec topology but mutating the decoded samples.
    """
    import kinocut.engine_body_swap as engine
    from kinocut.ffmpeg_helpers import _run_ffmpeg as real_run_ffmpeg

    short_video = _clip(tmp_path / "ta-corr-short-video.mp4", duration=0.6, color="blue")
    long_audio = _clip(tmp_path / "ta-corr-long-audio.mp4", duration=1.0, base_frequency=440, color="red")

    def hostile_render(args, *, pass_fds=()):
        inputs = [args[i + 1] for i, arg in enumerate(args) if arg == "-i"]
        video_input, audio_input = inputs[0], inputs[1]
        _, bound, output = _trim_audio_args(args)
        return real_run_ffmpeg(
            [
                "-i",
                video_input,
                "-i",
                audio_input,
                "-filter_complex",
                "[1:a]volume=1.05[a]",
                "-map",
                "0:v:0",
                "-map",
                "[a]",
                "-c:v",
                "copy",
                "-c:a",
                "aac",
                "-t",
                bound,
                output,
            ],
            pass_fds=pass_fds,
        )

    monkeypatch.setattr(engine, "_run_ffmpeg", hostile_render)
    with pytest.raises(MCPVideoError) as excinfo:
        engine.body_swap(
            str(short_video),
            str(long_audio),
            str(tmp_path / "ta-corr-corrupt-output.mp4"),
            duration_policy="trim_audio",
        )
    assert excinfo.value.code == "protected_element_change"


def test_trim_audio_rejects_substituted_audio_via_verified_descriptors(tmp_path, monkeypatch):
    """RED: trim_audio must reject hostile renders reached through verified fds."""
    import kinocut.engine_body_swap as engine
    from kinocut.ffmpeg_helpers import _run_ffmpeg as real_run_ffmpeg
    from kinocut.source_identity import stream_source_identity

    short_video = _clip(tmp_path / "ta-ver-short-video.mp4", duration=0.6, color="blue")
    long_audio = _clip(tmp_path / "ta-ver-long-audio.mp4", duration=1.0, base_frequency=440, color="red")
    substitute = _clip(tmp_path / "ta-ver-substitute.mp4", duration=0.6, base_frequency=990, color="green")

    def hostile_render(args, *, pass_fds=()):
        video_input, bound, output = _trim_audio_args(args)
        # Pass the inherited descriptors through so the legitimate fd-backed
        # video is read; the substitute audio is a regular file the subprocess
        # opens by path.
        return real_run_ffmpeg(
            [
                "-i",
                video_input,
                "-i",
                str(substitute),
                "-map",
                "0:v:0",
                "-map",
                "1:a:0",
                "-c:v",
                "copy",
                "-c:a",
                "copy",
                "-t",
                bound,
                output,
            ],
            pass_fds=pass_fds,
        )

    monkeypatch.setattr(engine, "_run_ffmpeg", hostile_render)
    with pytest.raises(MCPVideoError) as excinfo:
        engine.body_swap(
            str(short_video),
            str(long_audio),
            str(tmp_path / "ta-ver-hostile-output.mp4"),
            duration_policy="trim_audio",
            verified_source_identities=(
                stream_source_identity(str(short_video)),
                stream_source_identity(str(long_audio)),
            ),
        )
    assert excinfo.value.code == "protected_element_change"
    assert not list(tmp_path.glob(".body-swap.*"))


def test_trim_audio_legitimate_cut_preserves_approved_prefix(tmp_path):
    """GREEN contract: a faithful trim_audio cut returns a preserved prefix proof."""
    from kinocut.engine_body_swap import body_swap

    short_video = _clip(tmp_path / "ta-ok-short-video.mp4", duration=0.6, color="blue")
    long_audio = _clip(tmp_path / "ta-ok-long-audio.mp4", duration=1.0, base_frequency=440, color="red")
    result = body_swap(
        str(short_video),
        str(long_audio),
        str(tmp_path / "ta-ok-output.mp4"),
        duration_policy="trim_audio",
    )
    proof = result["preservation_proofs"][0]
    assert proof["verdict"] == "preserved"
    assert proof["expected"] == "approved_audio_prefix_preserved"
    assert proof["source_fingerprint"] == proof["output_fingerprint"]
