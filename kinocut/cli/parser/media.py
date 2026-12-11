"""Media CLI subcommands."""

from __future__ import annotations

import argparse

from ...validation import SUBTITLE_SAFE_AREA_PROFILE_NAMES, VALID_FORMATS


def add_parsers(subparsers: argparse._SubParsersAction) -> None:
    """Add media subcommands to the CLI parser."""
    _add_basic_media_parsers(subparsers)
    _add_extra_media_parsers(subparsers)
    _add_hls_parser(subparsers)


def _add_basic_media_parsers(subparsers: argparse._SubParsersAction) -> None:
    """Add basic media subcommands (resize, speed, convert, thumbnail, preview, storyboard, subtitles)."""
    # resize
    resize_p = subparsers.add_parser("resize", help="Resize a video")
    resize_p.add_argument("input", help="Input video file")
    resize_p.add_argument("-w", "--width", type=int, help="Target width")
    resize_p.add_argument("--height", type=int, help="Target height")
    resize_p.add_argument(
        "-a", "--aspect-ratio", choices=["16:9", "9:16", "1:1", "4:3", "4:5", "21:9"], help="Preset aspect ratio"
    )
    resize_p.add_argument("-q", "--quality", default="high", choices=["low", "medium", "high", "ultra"])
    resize_p.add_argument(
        "--fill-mode",
        "--fit-mode",
        dest="fit_mode",
        default="crop",
        choices=["crop", "blur", "reframe"],
        help="Fill mode when aspect ratios differ: crop (default), blur, or reframe",
    )
    resize_p.add_argument("-o", "--output", help="Output file path")

    # speed
    speed_p = subparsers.add_parser("speed", help="Change playback speed")
    speed_p.add_argument("input", help="Input video file")
    speed_p.add_argument("-f", "--factor", type=float, default=1.0, help="Speed multiplier (0.5=slow, 2.0=fast)")
    speed_p.add_argument("-o", "--output", help="Output file path")

    # convert
    convert_p = subparsers.add_parser("convert", help="Convert video format")
    convert_p.add_argument("input", help="Input video file")
    convert_p.add_argument(
        "-f",
        "--format",
        "--fmt",
        dest="fmt",
        default="mp4",
        choices=sorted(VALID_FORMATS),
        help="Output format",
    )
    convert_p.add_argument("-q", "--quality", default="high", choices=["low", "medium", "high", "ultra"])
    convert_p.add_argument("-o", "--output", help="Output file path")
    convert_p.add_argument("--two-pass", action="store_true", help="Encode mp4/mov in two passes; requires bitrate")
    convert_p.add_argument("--target-bitrate", type=int, help="Target video bitrate in kbps for two-pass encoding")

    # thumbnail
    thumb_p = subparsers.add_parser("thumbnail", help="Extract a single frame")
    thumb_p.add_argument("input", help="Input video file")
    thumb_p.add_argument("-t", "--timestamp", type=float, help="Time in seconds (default: 10%% of duration)")
    thumb_p.add_argument("-o", "--output", help="Output image path")

    # preview
    preview_p = subparsers.add_parser("preview", help="Generate a fast low-res preview")
    preview_p.add_argument("input", help="Input video file")
    preview_p.add_argument("-o", "--output", help="Output file path")
    preview_p.add_argument("-s", "--scale", type=int, default=4, help="Downscale factor (default: 4)")

    # storyboard
    storyboard_p = subparsers.add_parser("storyboard", help="Extract key frames as storyboard")
    storyboard_p.add_argument("input", help="Input video file")
    storyboard_p.add_argument("-o", "--output-dir", help="Output directory")
    storyboard_p.add_argument("-n", "--frames", type=int, default=8, help="Number of frames (default: 8)")

    _add_subtitles_parser(subparsers)


def _add_subtitles_parser(subparsers: argparse._SubParsersAction) -> None:
    """Add `subtitles`."""
    subs_p = subparsers.add_parser("subtitles", help="Burn .srt/.vtt/authored .ass subtitles into video")
    subs_p.add_argument("input", help="Input video file")
    subs_p.add_argument("subtitle", help="Subtitle file (.srt, .vtt, or authored .ass)")
    subs_p.add_argument(
        "--style",
        help="force_style override applied to any subtitle format including authored .ass "
        "(e.g. FontSize=24,PrimaryColour=&H00FFFFFF); omit to preserve an authored .ass "
        "file's own styles/positions",
    )
    subs_p.add_argument(
        "--caption-profile",
        choices=list(SUBTITLE_SAFE_AREA_PROFILE_NAMES),
        help=(
            "Lay out SRT/VTT captions for a platform safe area instead of the default style "
            "(vertical, horizontal, square) and report the caption QA verdict; not with --style"
        ),
    )
    subs_p.add_argument("-o", "--output", help="Output file path")


def _add_extra_media_parsers(subparsers: argparse._SubParsersAction) -> None:
    """Add extra media subcommands (crop, rotate, fade, export, extract-audio)."""
    # crop
    crop_p = subparsers.add_parser("crop", help="Crop a video to a region")
    crop_p.add_argument("input", help="Input video file")
    crop_p.add_argument("-w", "--width", type=int, required=True, help="Crop width in pixels")
    crop_p.add_argument("--height", type=int, required=True, help="Crop height in pixels")
    crop_p.add_argument("-x", type=int, default=None, help="X offset (default: center)")
    crop_p.add_argument("-y", type=int, default=None, help="Y offset (default: center)")
    crop_p.add_argument("-o", "--output", help="Output file path")

    # rotate
    rotate_p = subparsers.add_parser("rotate", help="Rotate and/or flip a video")
    rotate_p.add_argument("input", help="Input video file")
    rotate_p.add_argument(
        "-a", "--angle", type=int, default=0, choices=[0, 90, 180, 270], help="Rotation angle in degrees"
    )
    rotate_p.add_argument("--flip-h", action="store_true", help="Flip horizontally")
    rotate_p.add_argument("--flip-v", action="store_true", help="Flip vertically")
    rotate_p.add_argument("-o", "--output", help="Output file path")

    # fade
    fade_p = subparsers.add_parser("fade", help="Add fade in/out to video")
    fade_p.add_argument("input", help="Input video file")
    fade_p.add_argument("--fade-in", type=float, default=0.0, help="Fade in duration (seconds)")
    fade_p.add_argument("--fade-out", type=float, default=0.0, help="Fade out duration (seconds)")
    fade_p.add_argument("--crf", type=int, help="Override CRF value (0-51)")
    fade_p.add_argument(
        "--preset", choices=["ultrafast", "fast", "medium", "slow", "veryslow"], help="FFmpeg encoding preset"
    )
    fade_p.add_argument("-o", "--output", help="Output file path")

    # export
    export_p = subparsers.add_parser("export", help="Export video with quality settings")
    export_p.add_argument("input", help="Input video file")
    export_p.add_argument("-q", "--quality", default="high", choices=["low", "medium", "high", "ultra"])
    export_p.add_argument(
        "-f",
        "--format",
        "--fmt",
        dest="fmt",
        default="mp4",
        choices=["mp4", "webm", "gif", "mov"],
        help="Output format",
    )
    export_p.add_argument("-o", "--output", help="Output file path")
    export_p.add_argument("--c2pa-manifest", help="Optional C2PA manifest definition JSON for final mp4 signing")
    export_p.add_argument("--c2pa-tool", help="Optional path to the c2patool executable")
    export_p.add_argument("--c2pa-signer-path", help="Optional c2patool subprocess signer command")

    # extract_audio
    extract_p = subparsers.add_parser("extract-audio", help="Extract audio from video")
    extract_p.add_argument("input", help="Input video file")
    extract_p.add_argument(
        "-f", "--format", "--fmt", dest="audio_format", default="mp3", choices=["mp3", "aac", "wav", "ogg", "flac"]
    )
    extract_p.add_argument("-o", "--output", help="Output audio file path")


def _add_hls_parser(subparsers: argparse._SubParsersAction) -> None:
    """Register HLS packaging using the existing media engine."""
    parser = subparsers.add_parser("hls-segment", help="Create local HLS playlists and video segments")
    parser.add_argument("input", help="Input video file")
    parser.add_argument("-o", "--output-dir", help="Playlist and segment directory")
    parser.add_argument("--segment-duration", type=int, help="Target segment duration in seconds")
    parser.add_argument("--playlist-name", help="Master playlist filename")
    parser.add_argument("--qualities", nargs="+", help="Quality variants: low, medium, high, ultra")
