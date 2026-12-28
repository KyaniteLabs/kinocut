"""The ffprobe JSON readers must read real ffprobe 9.1 JSON verbatim.

Fixtures are verbatim stdout of the exact commands the product runs
(``kinocut.ffmpeg_helpers._run_ffprobe_json``) on a clip built as a 25 frame,
25 fps, 160x120 h264 mp4:

- ``ffprobe -v quiet -print_format json -show_format -show_streams plain.mp4``
- the same plus ``-count_frames`` for :func:`kinocut.engine_probe.probe_exact`.

Every asserted value is independently derivable from how the clip was built.
"""

from __future__ import annotations

import json

import pytest

from kinocut.defaults import DEFAULT_FPS
from kinocut.engine_probe import _build_video_info, _read_input_metadata, probe_exact
from kinocut.errors import InputFileError, ProcessingError

PROBE_JSON = """\
{
    "streams": [
        {
            "index": 0,
            "codec_name": "h264",
            "codec_long_name": "H.264 / AVC / MPEG-4 AVC / MPEG-4 part 10",
            "profile": "High",
            "level": 11,
            "codec_type": "video",
            "codec_tag_string": "avc1",
            "codec_tag": "0x31637661",
            "mime_codec_string": "avc1.64000b",
            "width": 160,
            "height": 120,
            "coded_width": 160,
            "coded_height": 120,
            "has_b_frames": 2,
            "sample_aspect_ratio": "1:1",
            "display_aspect_ratio": "4:3",
            "pix_fmt": "yuv420p",
            "chroma_location": "left",
            "field_order": "progressive",
            "is_avc": "true",
            "nal_length_size": "4",
            "id": "0x1",
            "r_frame_rate": "25/1",
            "avg_frame_rate": "25/1",
            "time_base": "1/12800",
            "start_pts": 0,
            "start_time": "0.000000",
            "duration_ts": 12800,
            "duration": "1.000000",
            "bit_rate": "135872",
            "bits_per_raw_sample": "8",
            "nb_frames": "25",
            "extradata_size": 46,
            "disposition": {
                "default": 1,
                "dub": 0,
                "original": 0,
                "comment": 0,
                "lyrics": 0,
                "karaoke": 0,
                "forced": 0,
                "hearing_impaired": 0,
                "visual_impaired": 0,
                "clean_effects": 0,
                "attached_pic": 0,
                "timed_thumbnails": 0,
                "non_diegetic": 0,
                "captions": 0,
                "descriptions": 0,
                "metadata": 0,
                "dependent": 0,
                "still_image": 0,
                "multilayer": 0
            },
            "tags": {
                "language": "und",
                "handler_name": "VideoHandler",
                "encoder": "Lavc63.24.100 libx264"
            }
        }
    ],
    "format": {
        "filename": "plain.mp4",
        "nb_streams": 1,
        "nb_programs": 0,
        "nb_stream_groups": 0,
        "format_name": "mov,mp4,m4a,3gp,3g2,mj2",
        "format_long_name": "QuickTime / MOV",
        "start_time": "0.000000",
        "duration": "1.000000",
        "size": "18135",
        "bit_rate": "145080",
        "probe_score": 100,
        "tags": {
            "major_brand": "isom",
            "minor_version": "512",
            "compatible_brands": "isomiso2avc1mp41",
            "encoder": "Lavf63.16.100"
        }
    }
}
"""

PROBE_COUNT_JSON = """\
{
    "streams": [
        {
            "index": 0,
            "codec_name": "h264",
            "codec_type": "video",
            "width": 160,
            "height": 120,
            "sample_aspect_ratio": "1:1",
            "pix_fmt": "yuv420p",
            "r_frame_rate": "25/1",
            "avg_frame_rate": "25/1",
            "nb_read_frames": "25"
        }
    ],
    "format": {
        "filename": "plain.mp4",
        "nb_streams": 1,
        "format_name": "mov,mp4,m4a,3gp,3g2,mj2",
        "start_time": "0.000000",
        "duration": "1.000000",
        "size": "18135",
        "bit_rate": "145080"
    }
}
"""


def test_real_probe_json_reports_the_built_clip():
    data = json.loads(PROBE_JSON)
    info = _build_video_info("descriptor-backed-source", data)
    # Built as 160x120 @ 25 fps h264 in an mp4 container holding 25 frames.
    assert (info.width, info.height) == (160, 120)
    assert info.fps == pytest.approx(25.0)
    assert info.codec == "h264"
    assert info.duration == pytest.approx(1.0)
    assert info.pix_fmt == "yuv420p"
    assert info.sample_aspect_ratio == "1:1"
    assert info.rotation == 0
    assert info.audio_codec is None
    assert info.audio_stream_count == 0
    assert info.bitrate == 145080
    assert info.size_bytes == 18135
    assert info.format == "mov,mp4,m4a,3gp,3g2,mj2"


def test_real_probe_json_without_video_stream_fails_closed():
    data = json.loads(PROBE_JSON)
    del data["streams"]
    with pytest.raises(InputFileError, match="No video stream found"):
        _build_video_info("descriptor-backed-source", data)


def test_attached_pic_zero_frame_rate_does_not_poison_fps():
    # ffprobe reports r_frame_rate "0/1" for attached-pic streams; the parser
    # must fall back to DEFAULT_FPS instead of returning 0 (code comment).
    data = json.loads(PROBE_JSON)
    data["streams"][0]["r_frame_rate"] = "0/1"
    info = _build_video_info("descriptor-backed-source", data)
    assert info.fps == pytest.approx(DEFAULT_FPS)


def test_real_probe_exact_reads_the_decoded_frame_count(tmp_path, monkeypatch):
    source = tmp_path / "plain.mp4"
    source.write_bytes(b"\x00")
    monkeypatch.setattr(
        "kinocut.engine_probe._run_ffprobe_json",
        lambda path, *, pass_fds=(), count_frames=False, timeout=None: json.loads(PROBE_COUNT_JSON),
    )
    info = probe_exact(str(source))
    # The clip was rendered with exactly 25 input frames at 25 fps.
    assert info.frame_count == 25
    assert info.frame_count_source == "decoded"
    assert info.r_frame_rate == "25/1"
    assert info.avg_frame_rate == "25/1"


def test_probe_fails_closed_when_ffprobe_output_is_rejected(tmp_path, monkeypatch):
    source = tmp_path / "plain.mp4"
    source.write_bytes(b"\x00")
    monkeypatch.setattr(
        "kinocut.engine_probe._run_ffprobe_json",
        lambda *args, **kwargs: (_ for _ in ()).throw(ProcessingError("ffprobe", 1, "")),
    )
    with pytest.raises(InputFileError, match="Not a valid video file"):
        _read_input_metadata(str(source), require_video=True)
