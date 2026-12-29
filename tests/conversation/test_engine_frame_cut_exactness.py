"""Engine ``frame_cut`` exactness: fractional-rate sources, packet-time measurement, Matroska outputs.

The audit found the frame-indexed cut losing the last kept frame on sources whose time base is
coarse (an AVI whose stream time base is one frame period), refusing honest cuts (an MPEG-TS
whose packet side data blinded the packet-time probe, a Matroska whose millisecond timestamps
counted a frame short, and every cut written to a container ffprobe reports no stream duration
for), and passing a lossy cut (a source that puts two frames in one slot of the cut's rate).
"""

from __future__ import annotations

import subprocess

import pytest

import kinocut.engine_edit as engine_edit
from kinocut.engine_edit import _assert_frame_cut_output, _source_frame_slots, frame_cut
from kinocut.engine_probe import probe_exact
from kinocut.errors import MCPVideoError
from kinocut.ffmpeg_helpers import _run_ffmpeg


def _frames(path) -> int:
    return probe_exact(str(path)).frame_count


def _fractional_rate_avi(path, fps: str, *, with_audio: bool = False) -> str:
    """One second of an AVI/mpeg4 source at a fractional rate, optionally with sound.

    The AVI muxer gives the stream a time base as coarse as one frame period, so every filter
    time lands on a frame boundary and a half-frame trim endpoint rounds past the last frame.
    """
    args = ["-loglevel", "error", "-f", "lavfi", "-i", f"testsrc2=r={fps}:s=64x64:d=1"]
    if with_audio:
        args += ["-f", "lavfi", "-i", "sine=frequency=440:duration=1:sample_rate=48000", "-c:a", "mp2"]
    args += ["-c:v", "mpeg4", "-f", "avi", str(path)]
    _run_ffmpeg(args)
    return str(path)


@pytest.mark.parametrize("fps", ["30000/1001", "24000/1001"])
@pytest.mark.parametrize("with_audio", [False, True], ids=["silent", "with-audio"])
def test_a_fractional_rate_cut_keeps_its_last_frame(tmp_path, fps, with_audio) -> None:
    """``keep [[7, 19]]`` at 29.97 or 23.976 fps must render 12 frames, not refuse an honest cut.

    The preliminary trim used to end at the half-frame boundary before the first unkept frame;
    on a coarse time base that endpoint rounds below the last kept frame and drops it.
    """
    source = _fractional_rate_avi(
        tmp_path / f"src-{fps.replace('/', '-')}-{with_audio}.avi", fps, with_audio=with_audio
    )
    output = tmp_path / f"cut-{fps.replace('/', '-')}-{with_audio}.mp4"
    num, den = (int(part) for part in fps.split("/"))
    frame_cut(source, [[7, 19]], num, den, None, output_path=str(output))
    assert _frames(output) == 12


def _eleven_frame_transport_stream(path) -> str:
    """An MPEG-TS whose packets carry side data, eleven frames at 30 fps."""
    _run_ffmpeg(
        [
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            "testsrc2=r=30:s=64x64:d=0.34",
            "-c:v",
            "mpeg2video",
            "-pix_fmt",
            "yuv420p",
            "-f",
            "mpegts",
            str(path),
        ]
    )
    return str(path)


def test_transport_stream_side_data_does_not_blind_the_exactness_check(tmp_path) -> None:
    """``[[0, 15]]`` on an 11-frame MPEG-TS must keep the 11 frames, not refuse them.

    The packet-time probe used to read ``ffprobe -of csv=p=0``, where the stream's side data
    prints inside the packet lines and ``float()`` rejects the line, so the slot count came
    back unmeasured and an honest cut was refused.
    """
    source = _eleven_frame_transport_stream(tmp_path / "src.ts")
    output = tmp_path / "cut.mp4"
    frame_cut(source, [[0, 15]], 30, 1, None, output_path=str(output))
    assert _frames(output) == 11
    # a real loss still refuses: the output holds frame 0 too, which the range [(1, 16)] does not
    # name, and the slot count the source holds in that range is measured through the side data
    with pytest.raises(MCPVideoError) as info:
        _assert_frame_cut_output(str(output), source, [(1, 16)], fps_num=30, fps_den=1, has_audio=False)
    assert info.value.code == "frame_cut_output_mismatch"
    assert "decoded to 11 frames of the 15 kept, the 10 their slots hold" in str(info.value)


def test_millisecond_matroska_timestamps_count_by_nearest_slot(tmp_path) -> None:
    """An 11-frame Matroska at 23.976 fps cut with ``[[0, 15]]`` must keep its 11 frames.

    Matroska stamps in milliseconds, so the last frame sits at 0.417 s: 9.998 slots, which the
    old floor-with-a-millisecond read as slot 9 and made an 11-frame source look like 10.
    """
    source = tmp_path / "src.mkv"
    _run_ffmpeg(
        [
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            "testsrc2=r=24000/1001:s=64x64:d=0.44",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            str(source),
        ]
    )
    assert _frames(source) == 11
    output = tmp_path / "cut.mp4"
    frame_cut(str(source), [[0, 15]], 24000, 1001, None, output_path=str(output))
    assert _frames(output) == 11


def _sounding_source(path) -> str:
    """A one-second 30 fps clip with a 0.8 s audio track."""
    _run_ffmpeg(
        [
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            "testsrc2=r=30:s=64x64:d=1",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:duration=0.8:sample_rate=48000",
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            "-c:a",
            "aac",
            str(path),
        ]
    )
    return str(path)


def test_a_matroska_output_measures_what_ffprobe_does_not_report(tmp_path) -> None:
    """A cut written to ``.mkv`` is kept when honest and refused when a frame is missing.

    Matroska streams come back from ffprobe with no duration, so every such cut used to be
    refused with a "duration could not be measured" pair; the durations are now measured from
    the decoded frames and samples when the container does not report them.
    """
    source = _sounding_source(tmp_path / "src.mp4")
    output = tmp_path / "cut.mkv"
    frame_cut(source, [[0, 12]], 30, 1, None, output_path=str(output))
    assert _frames(output) == 12
    # the exactness check passes on the Matroska output itself, both streams measured
    _assert_frame_cut_output(str(output), source, [(0, 12)], fps_num=30, fps_den=1, has_audio=True)
    # a range naming frames the output does not hold still refuses, with the real count
    with pytest.raises(MCPVideoError) as info:
        _assert_frame_cut_output(str(output), source, [(0, 20)], fps_num=30, fps_den=1, has_audio=True)
    assert "decoded to 12 frames of the 20 kept, the 20 their slots hold" in str(info.value)


def test_a_matroska_output_refuses_a_cut_that_loses_the_audio(tmp_path) -> None:
    """Stripping the audio from an honest Matroska cut makes the exactness check refuse it."""
    source = _sounding_source(tmp_path / "src.mp4")
    output = tmp_path / "cut.mkv"
    frame_cut(source, [[0, 12]], 30, 1, None, output_path=str(output))
    stripped = tmp_path / "silent.mkv"
    _run_ffmpeg(["-loglevel", "error", "-i", str(output), "-an", "-c:v", "copy", str(stripped)])
    with pytest.raises(MCPVideoError) as info:
        _assert_frame_cut_output(str(stripped), source, [(0, 12)], fps_num=30, fps_den=1, has_audio=True)
    assert "the audio stream is missing from the output" in str(info.value)


def test_an_mpeg_ts_output_is_kept_when_its_audio_is_there(tmp_path) -> None:
    """A cut written to ``.ts`` is kept: ffprobe only estimates an MPEG-TS stream's duration.

    Measured before this, the probe reported 0.747 s of audio for 1.024 s of decoded samples,
    so every such cut was refused as short although its sound was whole. The samples are now
    counted before a refusal.
    """
    source = _sounding_source(tmp_path / "src.mp4")
    output = tmp_path / "cut.ts"
    frame_cut(source, [[0, 25]], 30, 1, None, output_path=str(output))
    assert _frames(output) == 25


def test_an_mpeg_ts_output_with_short_audio_is_still_refused(tmp_path) -> None:
    """Counting the samples clears an honest MPEG-TS output and still refuses a short one."""
    source = _sounding_source(tmp_path / "src.mp4")
    output = tmp_path / "cut.ts"
    frame_cut(source, [[0, 25]], 30, 1, None, output_path=str(output))
    short = tmp_path / "short.ts"
    _run_ffmpeg(
        [
            "-loglevel",
            "error",
            "-i",
            str(output),
            "-map",
            "0:v:0",
            "-map",
            "0:a:0",
            "-c:v",
            "copy",
            "-af",
            "atrim=end=0.4",
            "-c:a",
            "aac",
            str(short),
        ]
    )
    with pytest.raises(MCPVideoError) as info:
        _assert_frame_cut_output(str(short), source, [(0, 25)], fps_num=30, fps_den=1, has_audio=True)
    assert "the audio stream runs 0.4" in str(info.value)
    assert "for 0.833333s of video" in str(info.value)


def test_a_webm_output_measures_what_ffprobe_does_not_report(tmp_path) -> None:
    """The exactness check passes on an honest cut written to ``.webm``, audio included.

    WebM is Matroska: ffprobe reports no stream durations, so the check needs the decoded-frame
    measurement (the render itself cannot yet write WebM, which only takes VP8/VP9/AV1 video,
    so the honest cut is written here with the WebM codecs directly).
    """
    source = _sounding_source(tmp_path / "src.mp4")
    honest = tmp_path / "honest.mp4"
    frame_cut(source, [[0, 12]], 30, 1, None, output_path=str(honest))
    output = tmp_path / "cut.webm"
    _run_ffmpeg(
        [
            "-loglevel",
            "error",
            "-i",
            str(honest),
            "-c:v",
            "libvpx",
            "-c:a",
            "opus",
            "-strict",
            "-2",
            "-pix_fmt",
            "yuv420p",
            str(output),
        ]
    )
    _assert_frame_cut_output(str(output), source, [(0, 12)], fps_num=30, fps_den=1, has_audio=True)


def _collision_source(path) -> str:
    """Four frames of distinct content at 0, 0.016, 0.080, 0.120 s.

    Built from four one-frame clips whose durations set the offsets, encoded with a fine
    encoder time base so the timestamps survive. At 25 fps the first two frames share slot 0;
    ffprobe's ``r_frame_rate`` reads the close pair as a higher rate than ``avg_frame_rate``.
    """
    for index, color in enumerate(("red", "green", "blue", "white")):
        _run_ffmpeg(
            [
                "-loglevel",
                "error",
                "-f",
                "lavfi",
                "-i",
                f"color={color}:size=64x64",
                "-frames:v",
                "1",
                "-c:v",
                "libx264",
                "-preset",
                "ultrafast",
                "-pix_fmt",
                "yuv420p",
                str(path.parent / f"frame{index}.mp4"),
            ]
        )
    listing = path.with_suffix(".concat")
    listing.write_text(
        "file 'frame0.mp4'\nduration 0.016\n"
        "file 'frame1.mp4'\nduration 0.064\n"
        "file 'frame2.mp4'\nduration 0.040\n"
        "file 'frame3.mp4'\n"
    )
    _run_ffmpeg(
        [
            "-loglevel",
            "error",
            "-f",
            "concat",
            "-safe",
            "0",
            "-i",
            str(listing),
            "-fps_mode",
            "passthrough",
            "-enc_time_base",
            "1/90000",
            "-video_track_timescale",
            "90000",
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            "-pix_fmt",
            "yuv420p",
            str(path),
        ]
    )
    return str(path)


def test_a_source_that_puts_two_frames_in_one_slot_is_refused(tmp_path) -> None:
    """Cutting the collision source at 25 fps must refuse, naming the frames and the rate.

    2.5.x passed this cut: ``fps`` silently keeps one of the two frames that share slot 0 and
    the count and duration still match, so nothing but the packet times can catch it.
    """
    source = _collision_source(tmp_path / "collide.mp4")
    output = tmp_path / "cut.mp4"
    with pytest.raises(MCPVideoError) as info:
        frame_cut(source, [[0, 4]], 25, 1, None, output_path=str(output))
    assert info.value.code == "frame_cut_slot_collision"
    message = str(info.value)
    assert "two pictures in frame slot 0 of 25/1" in message
    assert "at 0.000000 s and" in message
    assert not output.exists()


def test_a_source_cut_at_its_true_spacing_is_not_refused_on_the_collision_rule(tmp_path) -> None:
    """At a 125 fps slot rate the same source gives every frame its own slot: no collision.

    The rule is read straight off the packet times: at 25 fps the first two packets land in
    slot 0 of the kept range, at 125 fps they sit two slots apart. (An end-to-end 125 fps cut
    of this source is noisy for another reason: ffprobe's ``r_frame_rate`` for the close pair
    is 48000/1001, and that coarse filter time base shifts the decoded times, so the render's
    frame count mismatches on the count rule, not this one.)
    """
    source = _collision_source(tmp_path / "collide.mp4")
    colliding = _source_frame_slots(source, [(0, 4)], 25, 1)
    assert colliding.collision is not None and colliding.collision[0] == 0
    assert colliding.slots == 4
    spaced = _source_frame_slots(source, [(0, 4)], 125, 1)
    assert spaced.collision is None
    assert spaced.slots == 4  # the slot between the two pictures shows the one before it: the keep's own length


def _preroll_mov(path) -> str:
    """A MOV holding fifty packets, its first five discard-marked preroll at negative timestamps.

    It shows forty-five frames; written under FFmpeg 7.1, whose muxer drops the last packet of a
    passthrough render, forty-four. The test reads the count off the file instead of naming it.
    """
    _run_ffmpeg(
        [
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            "testsrc2=s=64x64:r=25:d=2",
            "-f",
            "lavfi",
            "-i",
            "sine=f=550:r=48000:d=3",
            "-map",
            "0:v",
            "-map",
            "1:a",
            "-c:v",
            "libx264",
            "-c:a",
            "pcm_s16le",
            "-vf",
            "setpts=PTS-5",
            "-avoid_negative_ts",
            "disabled",
            "-fps_mode",
            "passthrough",
            str(path),
        ]
    )
    return str(path)


def test_a_preroll_mov_is_cut_by_the_frames_it_shows(tmp_path) -> None:
    """A cut keeping frames 0 to 49 of a MOV that shows 45 must pass, with all 45 frames.

    Every packet was counted as a slot, so a file whose first packets are discard-marked held
    fifty slots for forty-five frames, and the honest cut was refused as 45 frames of the 50
    kept. A discard-marked packet is not picture: the render never shows it.
    """
    source = _preroll_mov(tmp_path / "preroll.mov")
    shown = _frames(source)
    assert shown < 50, "the discard-marked preroll packets are not picture"
    output = tmp_path / "cut.mp4"
    frame_cut(source, [[0, 50]], 25, 1, None, output_path=str(output))
    assert _frames(output) == shown


def _uneven_source(path) -> str:
    """Ten frames of distinct content at 0, 16, 80, 120, ... ms, whose rates give the spacing away.

    A 25 fps Matroska whose frames do not sit one slot apart: the advertised rates do not expose
    the collision (FFmpeg 9.1 reads ``25/1`` for both, so the old rate shortcut exempted the
    source), and nothing but the packet times can tell frames 0 and 1 share slot 0. FFV1 keeps
    the luma exact: frame N of ``20+20*N`` reads back at 20 apart.
    """
    _run_ffmpeg(
        [
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            "nullsrc=s=64x64:r=25:d=0.4,geq=lum='20+20*N':cb=128:cr=128",
            "-vf",
            "settb=1/1000,setpts='if(eq(N,1),16,40*N)'",
            "-fps_mode",
            "passthrough",
            "-enc_time_base",
            "1/1000",
            "-c:v",
            "ffv1",
            str(path),
        ]
    )
    return str(path)


def _first_lumas(path, count: int) -> list[int]:
    """The first ``count`` decoded luma values, one per frame."""
    raw = subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-i",
            str(path),
            "-vf",
            "scale=1:1",
            "-pix_fmt",
            "gray",
            "-fps_mode",
            "passthrough",
            "-f",
            "rawvideo",
            "-",
        ],
        capture_output=True,
        check=True,
    ).stdout
    return list(raw[:count])


def test_the_packet_probe_runs_even_when_the_rates_look_constant(tmp_path, monkeypatch) -> None:
    """A 29.97 fps source cut as 30 fps sits 1.001 slots apart, and is probed like any other.

    Equal ``r_frame_rate`` and ``avg_frame_rate`` at or below the cut's rate used to skip the
    probe, but equal rates do not establish even spacing: a source can advertise 25/1 for both
    while holding two frames in one slot. Only the packet times can clear a source, so they are
    read for every cut.
    """
    source = tmp_path / "src.mp4"
    _run_ffmpeg(
        [
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            "testsrc2=r=30000/1001:s=64x64:d=0.5",
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            "-pix_fmt",
            "yuv420p",
            str(source),
        ]
    )
    output = tmp_path / "cut.mp4"
    probed: list[str] = []
    real = engine_edit._source_frame_slots

    def spy(path: str, keep: list[tuple[int, int]], fps_num: int, fps_den: int) -> engine_edit._FrameSlots:
        probed.append(path)
        return real(path, keep, fps_num, fps_den)

    monkeypatch.setattr(engine_edit, "_source_frame_slots", spy)
    frame_cut(str(source), [[0, 15]], 30, 1, None, output_path=str(output))
    assert probed == [str(source)]
    assert _frames(output) == 15


def test_a_source_with_equal_rates_but_uneven_frames_is_refused(tmp_path) -> None:
    """Frames at 0, 16 and 80 ms under a 25/1 cut refuse as ``frame_cut_slot_collision``.

    On FFmpeg 9.1 both ffprobe rates read 25/1, so the rate shortcut exempted this source from
    the packet probe, the ten-frame cut succeeded, and ``fps`` silently dropped frame 0: the
    decoded luma went from ``[5, 28, 51, ...]`` to ``[28, 28, 51, ...]``. The packet times see
    frames 0 and 1 in slot 0 and the cut is refused, on every version.
    """
    source = _uneven_source(tmp_path / "uneven.mkv")
    lumas = _first_lumas(source, 2)
    assert lumas[0] != lumas[1], "the first two frames must hold distinct content"
    assert _source_frame_slots(source, [(0, 10)], 25, 1).collision == (0, 0, 16_000)
    output = tmp_path / "cut.mp4"
    with pytest.raises(MCPVideoError) as raised:
        frame_cut(source, [[0, 10]], 25, 1, None, output_path=str(output))
    assert raised.value.code == "frame_cut_slot_collision"
    message = str(raised.value)
    assert "two pictures in frame slot 0 of 25/1" in message
    assert "at 0.000000 s and 0.016000 s" in message
    assert not output.exists()


def test_a_file_with_two_video_streams_is_cut_on_the_stream_the_render_maps(tmp_path) -> None:
    """A Matroska holding two 25 fps tracks cuts by the first track's packets, not both.

    The probe read every video stream (``-select_streams V``), so the second track's frames
    landed in the first track's slots and reported a false ``(0, 1, 0)`` collision that refused
    an honest cut of the stream the render maps.
    """
    source = tmp_path / "dual.mkv"
    _run_ffmpeg(
        [
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            "testsrc2=s=64x64:r=25:d=1",
            "-map",
            "0:v",
            "-map",
            "0:v",
            "-c:v",
            "ffv1",
            str(source),
        ]
    )
    assert _source_frame_slots(str(source), [(0, 26)], 25, 1).collision is None
    output = tmp_path / "cut.mp4"
    frame_cut(str(source), [[0, 26]], 25, 1, None, output_path=str(output))
    assert _frames(output) == 25


def _loose_container_source(path, *, muxer: str, audio_codec: str, audio_rate: int) -> str:
    """A 29.97 fps clip whose mono track starts 0.3 s after the first frame.

    The containers in the audit's honest refusals: the stream durations they report disagree
    with the decoded frames, or the codec's priming and padding are counted as sound.
    """
    _run_ffmpeg(
        [
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            "testsrc2=s=64x64:r=30000/1001:d=2.1",
            "-itsoffset",
            "0.3",
            "-f",
            "lavfi",
            "-i",
            f"sine=frequency=780:duration=1.4:sample_rate={audio_rate}",
            "-map",
            "0:v",
            "-map",
            "1:a",
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            "-c:a",
            audio_codec,
            "-ac",
            "1",
            "-fps_mode",
            "passthrough",
            "-f",
            muxer,
            str(path),
        ]
    )
    return str(path)


@pytest.mark.parametrize(
    ("muxer", "audio_codec", "audio_rate", "output_ext", "kept"),
    [
        ("matroska", "pcm_s16le", 22050, "mkv", 3),
        ("matroska", "pcm_s16le", 22050, "avi", 3),
        ("mpegts", "aac", 16000, "avi", 4),
        ("mpegts", "aac", 16000, "avi", 31),
    ],
    ids=["three-frames-mkv", "three-frames-avi", "four-frames-avi", "thirty-one-frames-avi"],
)
def test_an_honest_cut_is_kept_when_the_container_measures_loosely(
    tmp_path, muxer: str, audio_codec: str, audio_rate: int, output_ext: str, kept: int
) -> None:
    """Cuts whose streams report loose durations are kept, while real losses still refuse.

    Three frames into Matroska reported a 0.146 s video stream whose frames end at 0.100367 s;
    into AVI the same cut reported 0.185760 s of audio for 0.100000 s of video, and four and
    thirty-one frames from an MPEG-TS into AVI reported 0.256000 s and 1.152000 s: an AAC render
    in a container that carries no trim metadata runs its priming and trailing pad long, and
    none of that is sound the cut added. The decoded frames now decide a disagreeing video
    duration, and the audio tolerance carries one AAC frame of priming and one of padding.
    """
    source = _loose_container_source(
        tmp_path / f"src.{muxer}", muxer=muxer, audio_codec=audio_codec, audio_rate=audio_rate
    )
    output = tmp_path / f"cut.{output_ext}"
    frame_cut(source, [[0, kept]], 30000, 1001, None, output_path=str(output))
    assert _frames(output) == kept
