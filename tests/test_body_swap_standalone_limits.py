"""Real-media tests for the two standalone-audio limits around the body-swap proof.

A raw ADTS mix passes through a lossless canonical remux, because every container stores its
packets with the ADTS headers stripped. A FLAC mix's channel layout is read from the codec's own
bitstream, because FLAC fixes the channel order itself. Everything else here is what must stay
refused: substituted, re-encoded, truncated and frame-tampered ADTS, and layout labels on a codec
that does not fix the order.
"""

from __future__ import annotations

import subprocess

import pytest

from kinocut.errors import MCPVideoError
from kinocut.engine_runtime_utils import _ffmpeg
from kinocut.source_identity import immutable_verified_snapshot_available


pytestmark = pytest.mark.skipif(
    not immutable_verified_snapshot_available(),
    reason="immutable verified source snapshots are unavailable",
)


def _clip(path, *, color: str = "blue"):
    """A one-second video with no audio of its own."""
    subprocess.run(
        [
            _ffmpeg(),
            "-y",
            "-f",
            "lavfi",
            "-i",
            f"color=c={color}:s=160x90:r=24:d=1.0",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-an",
            str(path),
        ],
        check=True,
        capture_output=True,
        timeout=30,
    )
    return path


def _adts(path, *, frequency: int = 440):
    subprocess.run(
        [
            _ffmpeg(),
            "-y",
            "-f",
            "lavfi",
            "-i",
            f"sine=frequency={frequency}:duration=1.0",
            "-ar",
            "48000",
            "-ac",
            "2",
            "-c:a",
            "aac",
            "-b:a",
            "128k",
            "-f",
            "adts",
            str(path),
        ],
        check=True,
        capture_output=True,
        timeout=30,
    )
    return path


def _adts_frames(path) -> list[bytes]:
    """An ADTS file's frames, each still carrying its header, read from the frame-length fields."""
    data = path.read_bytes()
    frames, offset = [], 0
    while offset < len(data):
        assert data[offset] == 0xFF and data[offset + 1] & 0xF0 == 0xF0, f"no ADTS sync at {offset}"
        length = ((data[offset + 3] & 0x03) << 11) | (data[offset + 4] << 3) | (data[offset + 5] >> 5)
        frames.append(data[offset : offset + length])
        offset += length
    assert offset == len(data), "ADTS frames do not tile the file"
    return frames


def _flac51(path, *, frequency: int = 440):
    """A one-second six-channel FLAC, whose format states its own channel order."""
    subprocess.run(
        [
            _ffmpeg(),
            "-y",
            "-f",
            "lavfi",
            "-i",
            f"sine=frequency={frequency}:duration=1.0",
            "-af",
            "aformat=channel_layouts=5.1",
            "-c:a",
            "flac",
            str(path),
        ],
        check=True,
        capture_output=True,
        timeout=30,
    )
    return path


def _container_carries_flac(approved, container, tmp_path) -> bool:
    probe = subprocess.run(
        [
            _ffmpeg(),
            "-y",
            "-v",
            "error",
            "-i",
            str(approved),
            "-map",
            "0:a",
            "-c:a",
            "copy",
            str(tmp_path / f"probe.{container}"),
        ],
        capture_output=True,
        text=True,
        timeout=30,
    )
    return probe.returncode == 0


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


def _decoded_surround(path) -> bytes:
    """A file's first audio stream decoded to its own six channels as 16-bit PCM."""
    return subprocess.run(
        [
            _ffmpeg(),
            "-v",
            "error",
            "-i",
            str(path),
            "-map",
            "0:a:0",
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


@pytest.fixture
def clip(tmp_path):
    return _clip(tmp_path / "clip.mp4", color="red")


@pytest.mark.parametrize("container", ["mp4", "mkv", "mov"])
def test_body_swap_preserves_a_raw_adts_mix(tmp_path, clip, container):
    """A raw ADTS AAC file is the same audio in every container that copies it.

    FFmpeg's ADTS demuxer hands out every frame with its seven-byte header on, and every muxer
    strips that header again (48 frames made the copies 336 bytes shorter here), so the headered
    file never hashed like its own faithful copies. The proof now reads the approved mix through a
    lossless remux into the form a container stores it in.

    Before this, every one of these renders was rejected as ``protected_element_change``.
    """
    from kinocut.engine_body_swap import body_swap

    approved = _adts(tmp_path / "mix.aac")
    stored = tmp_path / "stored.mkv"
    subprocess.run(
        [_ffmpeg(), "-y", "-i", str(approved), "-map", "0:a", "-c:a", "copy", str(stored)],
        check=True,
        capture_output=True,
        timeout=30,
    )
    result = body_swap(str(clip), str(approved), str(tmp_path / f"output.{container}"))

    proof = result["preservation_proofs"][0]
    assert proof["verdict"] == "preserved"
    assert proof["source_fingerprint"] == proof["output_fingerprint"]
    # An oracle the proof does not use: the render stored the approved packets, as any container
    # stores them (headers off), and not some other mix that was never approved.
    assert _packet_data(stored) == _packet_data(tmp_path / f"output.{container}")


@pytest.mark.parametrize("container", ["mp4", "mkv"])
def test_body_swap_preserves_a_5_1_flac(tmp_path, clip, container):
    """A 5.1 FLAC whose MP4 copy is labelled ``5.1(side)`` holds the same audio.

    FLAC's bitstream fixes the channel order, so the container's label cannot change what a
    decoder produces: both files here decode to byte-identical six-channel PCM. The layout is
    therefore read from the channel count, and only the sound is compared.

    Before this, the MP4 render was rejected as ``protected_element_change`` on the label alone.
    """
    from kinocut.engine_body_swap import body_swap

    approved = _flac51(tmp_path / "mix.flac")
    if not _container_carries_flac(approved, container, tmp_path):
        pytest.skip(f"this FFmpeg cannot carry FLAC in {container}")
    result = body_swap(str(clip), str(approved), str(tmp_path / f"output.{container}"))

    proof = result["preservation_proofs"][0]
    assert proof["verdict"] == "preserved"
    assert proof["source_fingerprint"] == proof["output_fingerprint"]
    assert _packet_data(approved) == _packet_data(tmp_path / f"output.{container}")
    assert _decoded_surround(approved) == _decoded_surround(tmp_path / f"output.{container}")


def test_trim_audio_still_preserves_a_5_1_flac_prefix(tmp_path, clip):
    """The trim proof gates topology through the same layout rule; a FLAC cut keeps passing."""
    from kinocut.engine_body_swap import body_swap

    approved = _flac51(tmp_path / "mix.flac")
    if not _container_carries_flac(approved, "mp4", tmp_path):
        pytest.skip("this FFmpeg cannot carry FLAC in MP4")
    short_video = _clip(tmp_path / "short-video.mp4", color="blue")
    result = body_swap(str(short_video), str(approved), str(tmp_path / "output.mp4"), duration_policy="trim_audio")

    proof = result["preservation_proofs"][0]
    assert proof["verdict"] == "preserved"
    assert proof["expected"] == "approved_audio_prefix_preserved"


def _hostile_render(
    engine,
    real_run_ffmpeg,
    *,
    use_audio=None,
    audio_codec="copy",
    extra=(),
):
    """A render step that betrays the approved audio, leaving the canonical remux alone.

    The engine's own lossless remux of a raw ADTS mix runs through the same ``_run_ffmpeg`` seam;
    it reads the approved file, so a hostile renderer passes it through untouched and betrays only
    the render, whose second input is the approved mix.
    """

    def hostile(args, *, pass_fds=()):
        if str(args[-1]).endswith("approved-audio.mkv"):
            return real_run_ffmpeg(args, pass_fds=pass_fds)
        if use_audio is not None:
            first = args.index("-i")
            args = [*args[: first + 2], "-i", str(use_audio), *args[first + 4 :]]
        return real_run_ffmpeg(
            [*args[: args.index("-c:a")], "-c:a", audio_codec, *extra, args[-1]],
            pass_fds=pass_fds,
        )

    return hostile


def test_body_swap_rejects_a_substituted_adts_mix(tmp_path, clip, monkeypatch):
    """A hostile renderer puts a different ADTS mix in the output: same format, other sound."""
    import kinocut.engine_body_swap as engine
    from kinocut.ffmpeg_helpers import _run_ffmpeg as real_run_ffmpeg

    approved = _adts(tmp_path / "approved-440.aac")
    other = _adts(tmp_path / "other-880.aac", frequency=880)
    monkeypatch.setattr(
        engine,
        "_run_ffmpeg",
        _hostile_render(engine, real_run_ffmpeg, use_audio=other),
    )
    with pytest.raises(MCPVideoError) as excinfo:
        engine.body_swap(str(clip), str(approved), str(tmp_path / "hostile.mp4"))

    assert excinfo.value.code == "protected_element_change"


def test_body_swap_rejects_a_re_encoded_adts_mix(tmp_path, clip, monkeypatch):
    """A hostile renderer re-encodes the approved ADTS mix on the way into the output."""
    import kinocut.engine_body_swap as engine
    from kinocut.ffmpeg_helpers import _run_ffmpeg as real_run_ffmpeg

    approved = _adts(tmp_path / "approved.aac")
    monkeypatch.setattr(
        engine,
        "_run_ffmpeg",
        _hostile_render(engine, real_run_ffmpeg, audio_codec="aac"),
    )
    with pytest.raises(MCPVideoError) as excinfo:
        engine.body_swap(str(clip), str(approved), str(tmp_path / "hostile.mp4"))

    assert excinfo.value.code == "protected_element_change"


def test_body_swap_rejects_a_truncated_adts_mix(tmp_path, clip, monkeypatch):
    """A hostile renderer copies only the front half of the approved mix into the output."""
    import kinocut.engine_body_swap as engine
    from kinocut.ffmpeg_helpers import _run_ffmpeg as real_run_ffmpeg

    approved = _adts(tmp_path / "approved.aac")
    monkeypatch.setattr(
        engine,
        "_run_ffmpeg",
        _hostile_render(engine, real_run_ffmpeg, extra=("-t", "0.5")),
    )
    with pytest.raises(MCPVideoError) as excinfo:
        engine.body_swap(str(clip), str(approved), str(tmp_path / "hostile.mp4"))

    assert excinfo.value.code == "protected_element_change"


def test_body_swap_rejects_an_adts_mix_with_one_changed_frame(tmp_path, clip, monkeypatch):
    """A hostile renderer flips one payload byte in one frame of the approved mix."""
    import kinocut.engine_body_swap as engine
    from kinocut.ffmpeg_helpers import _run_ffmpeg as real_run_ffmpeg

    approved = _adts(tmp_path / "approved.aac")
    frames = _adts_frames(approved)
    assert len(frames) > 3
    mutated = bytearray(frames[2])
    mutated[10] ^= 0x40  # past the seven-byte header: inside the coded frame
    tampered = tmp_path / "tampered.aac"
    tampered.write_bytes(b"".join([*frames[:2], bytes(mutated), *frames[3:]]))
    monkeypatch.setattr(
        engine,
        "_run_ffmpeg",
        _hostile_render(engine, real_run_ffmpeg, use_audio=tampered),
    )
    with pytest.raises(MCPVideoError) as excinfo:
        engine.body_swap(str(clip), str(approved), str(tmp_path / "hostile.mp4"))

    assert excinfo.value.code == "protected_element_change"


def test_body_swap_rejects_a_substituted_5_1_flac(tmp_path, clip, monkeypatch):
    """A hostile renderer puts another six-channel FLAC in the output.

    Reading the layout from the channel count must not soften the bytes: another mix of the same
    shape is still refused on its packets.
    """
    import kinocut.engine_body_swap as engine
    from kinocut.ffmpeg_helpers import _run_ffmpeg as real_run_ffmpeg

    approved = _flac51(tmp_path / "approved-440.flac")
    other = _flac51(tmp_path / "other-880.flac", frequency=880)
    monkeypatch.setattr(
        engine,
        "_run_ffmpeg",
        _hostile_render(engine, real_run_ffmpeg, use_audio=other),
    )
    with pytest.raises(MCPVideoError) as excinfo:
        engine.body_swap(str(clip), str(approved), str(tmp_path / "hostile.mp4"))

    assert excinfo.value.code == "protected_element_change"


def test_body_swap_rejects_a_pcm_mix_whose_labels_differ(tmp_path, clip):
    """Labels still gate a codec that does not fix the channel order.

    A PCM WAV stating ``5.1(side)`` copied into MKV, which states no layout, is heard as 5.1: the
    label decides, and the render is refused.
    """
    from kinocut.engine_body_swap import body_swap

    built = subprocess.run(
        [
            _ffmpeg(),
            "-y",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:duration=1.0",
            "-af",
            "aformat=channel_layouts=5.1(side),pan=5.1(side)|c0=c0|c1=c0|c2=c0|c3=c0|c4=c0|c5=c0",
            "-c:a",
            "pcm_s16le",
            str(tmp_path / "mix.wav"),
        ],
        capture_output=True,
        text=True,
        timeout=30,
    )
    if built.returncode != 0:
        pytest.skip(f"this FFmpeg cannot write 5.1(side) into WAV: {built.stderr.strip()[-120:]}")

    with pytest.raises(MCPVideoError) as excinfo:
        body_swap(str(clip), str(tmp_path / "mix.wav"), str(tmp_path / "output.mkv"))
    assert excinfo.value.code == "protected_element_change"


@pytest.mark.parametrize(
    ("codec", "stated", "channels", "assumed"),
    [
        ("flac", "5.1", 6, "5.1"),
        ("flac", "5.1(side)", 6, "5.1"),
        ("flac", "6 channels", 6, "5.1"),
        (None, None, 6, "5.1"),
        ("flac", "stereo", 2, "stereo"),
        ("flac", "unknown", 9, None),
        ("aac", "5.1", 6, "5.1"),
        ("aac", "5.1(side)", 6, "5.1(side)"),
    ],
)
def test_a_fixed_order_codec_reads_its_layout_from_the_channel_count(codec, stated, channels, assumed):
    """FLAC states the channel order in its own bitstream, so its container label is noise; an AAC
    stream is heard the way its container labels it, as before."""
    from kinocut.engine_body_swap import _assumed_layout

    assert _assumed_layout({"codec_name": codec, "channel_layout": stated, "channels": channels}) == assumed


def test_the_adts_fingerprint_still_names_the_container_and_the_canonical_audio_does_not(tmp_path):
    """Projects persist ``_audio_fingerprint`` in protection locks and human decisions.

    A lock on a raw ADTS mix must keep matching after this change, so that identity still covers
    the headered bytes. The preservation proof is what reads the mix in its canonical form.
    """
    import kinocut.engine_body_swap as engine

    mix = _adts(tmp_path / "mix.aac")
    remuxed = tmp_path / "mix.mkv"
    subprocess.run(
        [_ffmpeg(), "-y", "-i", str(mix), "-map", "0:a", "-c:a", "copy", str(remuxed)],
        check=True,
        capture_output=True,
        timeout=30,
    )

    assert engine._audio_fingerprint(str(mix)) != engine._audio_fingerprint(str(remuxed))
    canonical = engine._canonical_audio_evidence(str(mix), tmp_path, private_data=True)
    remuxed_evidence = engine._audio_evidence(str(remuxed), private_data=True)
    assert engine._fingerprint(engine._preserved_audio(canonical)) == engine._fingerprint(
        engine._preserved_audio(remuxed_evidence)
    )
