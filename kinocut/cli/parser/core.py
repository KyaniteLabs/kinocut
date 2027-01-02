"""Core CLI subcommands."""

from __future__ import annotations

import argparse


def add_parsers(subparsers: argparse._SubParsersAction) -> None:
    """Add core subcommands to the CLI parser."""
    _add_core_edit_parsers(subparsers)
    _add_core_style_parsers(subparsers)


def _add_core_edit_parsers(subparsers: argparse._SubParsersAction) -> None:
    """Add core editing subcommands (doctor, info, extract-frame, trim, merge, edit)."""
    direct = subparsers.add_parser("direct", help="Turn spoken direction into a reviewable edit plan")
    direct.add_argument("direction", help="The user's words, verbatim")
    direct.add_argument("-i", "--input", required=True)
    direct.add_argument("-o", "--output")
    direct.add_argument("--overwrite", action="store_true", help="Replace permitted existing output files")
    direct.add_argument(
        "--apply",
        action="store_true",
        help="Apply this direction after reviewing its defaults; questions still require review",
    )

    # conversation (voice V03 adapter): one canonical record per command line
    conversation = subparsers.add_parser(
        "conversation",
        help="Run a voice conversation command stream (one canonical record per line); --capabilities prints the voice_session report",
    )
    conversation.add_argument(
        "--capabilities", action="store_true", help="Print this host's voice_session capability report and exit"
    )
    conversation.add_argument("-i", "--input", help="Clip to open the session on")
    conversation.add_argument("--session-id", help="Conversation session id (required with --input)")
    conversation.add_argument(
        "--project-dir", default=None, help="Project store directory (default: the kinocut state dir /conversation)"
    )
    conversation.add_argument(
        "--edit-project-id", default=None, help="Pin the kernel edit project id (deterministic stores)"
    )
    conversation.add_argument(
        "--commands", default="-", help="JSON array or JSON-lines file of commands, or - for stdin (default)"
    )
    conversation.add_argument(
        "--no-strict-profile", action="store_true", help="Accept a source outside the strict kernel profile"
    )

    # doctor
    doctor_p = subparsers.add_parser("doctor", help="Diagnose core and optional integration dependencies")
    doctor_p.add_argument("--json", action="store_true", help="Output diagnostics as JSON")
    doctor_p.add_argument(
        "--for",
        dest="for_workload",
        choices=["repurpose", "subtitles", "offline-transcription", "hardware-export", "plan"],
        default=None,
        help="Run a workload-specific preflight check",
    )
    doctor_p.add_argument(
        "--plan",
        dest="plan_path",
        default=None,
        help="Path to a JSON plan when diagnosing with --for plan",
    )
    doctor_p.add_argument("--offline", action="store_true", help="Skip the Kinocut release check")

    # info
    info_p = subparsers.add_parser("info", help="Get video metadata")
    info_p.add_argument("input", help="Input video file")
    info_p.add_argument(
        "--exact",
        action="store_true",
        help="Also report the decoded frame count and raw r_frame_rate/avg_frame_rate (decodes the whole stream; slower)",
    )

    # extract-frame
    eframe_p = subparsers.add_parser("extract-frame", help="Extract a single frame from a video")
    eframe_p.add_argument("input", help="Input video file")
    eframe_p.add_argument(
        "-t", "--time", dest="timestamp", type=float, help="Time in seconds (default: 10 pct of duration)"
    )
    eframe_p.add_argument("-o", "--output", help="Output image path")

    _add_clip_edit_parsers(subparsers)


def _add_clip_edit_parsers(subparsers: argparse._SubParsersAction) -> None:
    """Add trim, merge, and timeline edit subcommands."""
    # trim
    trim_p = subparsers.add_parser("trim", help="Trim a video")
    trim_p.add_argument("input", help="Input video file")
    trim_p.add_argument("-s", "--start", default="0", help="Start time")
    trim_p.add_argument("-d", "--duration", help="Duration")
    trim_p.add_argument("-e", "--end", help="End time")
    trim_p.add_argument("--bpm", type=float, help="Enable musical bar:beat:sub times")
    trim_p.add_argument("--fps", type=float, default=30.0, help="Musical editing frame rate")
    trim_p.add_argument("--offset", type=float, default=0.0, help="Song origin in seconds")
    trim_p.add_argument("-o", "--output", help="Output file path")
    trim_p.add_argument("--accurate", action="store_true", help="Compatibility flag; trims are always frame-accurate")

    # merge
    merge_p = subparsers.add_parser("merge", help="Merge multiple clips")
    merge_p.add_argument("inputs", nargs="+", help="Input video files")
    merge_p.add_argument(
        "-t",
        "--transition",
        default=None,
        choices=["fade", "dissolve", "wipe-left", "wipe-right", "wipe-up", "wipe-down"],
    )
    merge_p.add_argument(
        "--transitions",
        nargs="+",
        choices=["fade", "dissolve", "wipe-left", "wipe-right", "wipe-up", "wipe-down"],
        help="Per-pair transition types (overrides --transition)",
    )
    merge_p.add_argument("-td", "--transition-duration", type=float, default=1.0, help="Transition duration in seconds")
    merge_p.add_argument("-o", "--output", help="Output file path")

    # edit (timeline)
    edit_p = subparsers.add_parser("edit", help="Execute timeline-based edit from JSON")
    edit_p.add_argument("timeline", help="Path to timeline JSON file")
    edit_p.add_argument("-o", "--output", help="Output file path")


def _add_core_style_parsers(subparsers: argparse._SubParsersAction) -> None:
    """Add core style/template subcommands (blur, color-grade, templates, template, repurpose, video-extract-frame)."""
    # blur (convenience)
    blur_p = subparsers.add_parser("blur", help="Apply blur effect")
    blur_p.add_argument("input", help="Input video file")
    blur_p.add_argument("-r", "--radius", type=int, default=5, help="Blur radius (default: 5)")
    blur_p.add_argument("-s", "--strength", type=int, default=1, help="Blur strength (default: 1)")
    blur_p.add_argument("-o", "--output", help="Output file path")

    # color-grade (convenience)
    grade_p = subparsers.add_parser("color-grade", help="Apply color grading preset")
    grade_p.add_argument("input", help="Input video file")
    grade_p.add_argument(
        "-p", "--preset", default="warm", choices=["warm", "cool", "vintage", "cinematic", "noir"], help="Color preset"
    )
    grade_p.add_argument("-o", "--output", help="Output file path")

    # templates (list available templates)
    subparsers.add_parser("templates", help="List available video templates")

    # template (apply a template)
    template_p = subparsers.add_parser("template", help="Apply a video template")
    template_p.add_argument(
        "name",
        choices=["tiktok", "youtube-shorts", "instagram-reel", "youtube", "instagram-post"],
        help="Template name",
    )
    template_p.add_argument("input", help="Input video file")
    template_p.add_argument("--caption", help="Caption text (for tiktok, instagram)")
    template_p.add_argument("--title", help="Title text (for youtube-shorts, youtube)")
    template_p.add_argument("--music", help="Background music file")
    template_p.add_argument("--outro", help="Outro video file (for youtube)")
    template_p.add_argument("-o", "--output", help="Output file path")

    _add_repurpose_parsers(subparsers)

    # Effect commands

    # Transition commands

    # AI commands

    # Audio synthesis commands

    # Motion graphics commands

    # Layout commands

    # Audio-Video commands

    # Quality / Info commands

    # video-extract-frame
    eframe_p = subparsers.add_parser("video-extract-frame", help="Extract a single frame (alias for thumbnail)")
    eframe_p.add_argument("input", help="Input video file")
    eframe_p.add_argument("-t", "--timestamp", type=float, help="Time in seconds (default: 10%% of duration)")
    eframe_p.add_argument("-o", "--output", help="Output image path")


def _add_repurpose_parsers(subparsers: argparse._SubParsersAction) -> None:
    """Add `repurpose-plan` and `repurpose`."""
    from ...defaults import DEFAULT_QUALITY_GATE_SCORE

    repurpose_plan_p = subparsers.add_parser("repurpose-plan", help="Create a dry-run repurposing manifest")
    repurpose_plan_p.add_argument("input", help="Input video file")
    repurpose_plan_p.add_argument("-o", "--output-dir", help="Package output directory")
    repurpose_plan_p.add_argument("--platforms", nargs="+", help="Platforms to include")

    repurpose_p = subparsers.add_parser("repurpose", help="Render a local repurposing package")
    repurpose_p.add_argument("input", help="Input video file")
    repurpose_p.add_argument("-o", "--output-dir", help="Package output directory")
    repurpose_p.add_argument("--platforms", nargs="+", help="Platforms to include")
    repurpose_p.add_argument(
        "--fill-mode",
        "--fit-mode",
        dest="fit_mode",
        default="crop",
        choices=["crop", "blur", "reframe"],
        help="Fill mode when aspect ratios differ: crop (default), blur, or reframe",
    )
    repurpose_p.add_argument(
        "--clip-mode",
        dest="clip_mode",
        default="auto",
        choices=["auto", "highlight", "full"],
        help="Clip window selection mode: auto (default), highlight, or full",
    )
    repurpose_p.add_argument(
        "--target-duration",
        dest="target_duration",
        type=float,
        default=None,
        help="Target maximum duration in seconds when selecting a clip window",
    )
    repurpose_p.add_argument("--skip-release-checkpoint", action="store_true")
    repurpose_p.add_argument(
        "--legacy-captions",
        action="store_true",
        help=(
            "Keep the old caption style and placement on 16:9 and 1:1 variants instead of the platform "
            "safe-area layout; their caption QA then reports the captions as outside the safe area"
        ),
    )
    repurpose_p.add_argument("--min-score", type=float, default=DEFAULT_QUALITY_GATE_SCORE)
