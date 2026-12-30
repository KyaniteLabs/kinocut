"""Shared FFmpeg helper functions.

Centralises duplicated utilities used across engine modules so there is a
single authoritative copy of each helper.
"""

from __future__ import annotations

import contextlib
import copy
import math
import os
import re
import stat as _stat
import subprocess
import threading
from collections import OrderedDict
from collections.abc import Callable, Sequence
from typing import Any, BinaryIO

from .errors import InputFileError, MCPVideoError, ProcessingError, parse_ffmpeg_error
from .limits import (
    DEFAULT_FFMPEG_TIMEOUT,
    FFMPEG_STDERR_DIAGNOSTIC_BYTES,
    FFPROBE_TIMEOUT,
    MAX_FILE_SIZE_MB,
    MAX_SUBPROCESS_STDOUT_BYTES,
    MAX_FFMPEG_PIPE_BYTES,
)
from . import publication
from .offline import offline_media_command as _offline_media_command
from .publication import _staging, note_operation_write as _note_operation_write, record_operation_input
from .publication._operation import _reject_self_overwrite as _reject_self_overwrite
from .publication._policy import _validate_write_path as _validate_write_path
from .validation_errors import exception_kind, rejected_value

_atomic_artifact = publication.atomic_artifact
_atomic_output = publication.atomic_output
_open_staged_writer = publication.open_staged_writer
_owns_operation_output = publication.owns_operation_output
_reset_operation_inputs = publication.reset_operation_inputs
_validate_artifact_location = publication.validate_artifact_location
_validate_artifact_path = publication.validate_artifact_path
_validate_output_path = publication.validate_output_path


def _validate_input_path(path: str, *, record_operation: bool = True) -> str:
    """Resolve an existing input and reject null bytes or oversized files.

    Explicit in-place finalization may omit new input registration; previously
    registered inputs still remain protected by the write-path guard.
    """
    if "\x00" in path:
        raise InputFileError(path, "Path contains null bytes")
    resolved = os.path.realpath(path)
    if not os.path.isfile(resolved):
        raise InputFileError(resolved)
    try:
        size_mb = os.path.getsize(resolved) / (1024 * 1024)
    except OSError as e:
        raise InputFileError(resolved, f"Cannot read file size: {exception_kind(e)}") from None
    if size_mb > MAX_FILE_SIZE_MB:
        raise InputFileError(
            resolved,
            f"File size ({size_mb:.1f} MB) exceeds maximum of {MAX_FILE_SIZE_MB} MB",
        )
    if record_operation:
        record_operation_input(resolved)
    return resolved


def _validate_project_path(path: str) -> str:
    """Validate a project directory path."""
    if "\x00" in path:
        raise InputFileError(path, "Path contains null bytes")
    resolved = os.path.realpath(path)
    if not os.path.isdir(resolved):
        raise InputFileError(resolved, "Directory does not exist")
    return resolved


def _validate_artifact_input_path(path: str) -> str:
    """Read a saved artifact without granting permission to overwrite it."""
    _validate_artifact_location(path, "Artifact path")
    return _validate_input_path(path, record_operation=False)


def _run_command(
    cmd: list[str],
    timeout: int = DEFAULT_FFMPEG_TIMEOUT,
    *,
    pass_fds: tuple[int, ...] = (),
    stderr_sink: BinaryIO | None = None,
    stdout_sink: BinaryIO | None = None,
    stdout_limit: int = MAX_SUBPROCESS_STDOUT_BYTES,
) -> subprocess.CompletedProcess[str]:
    """Run an arbitrary command with timeout and error handling.

    Bare ``ffmpeg``/``ffprobe`` names are replaced with the resolved runtime
    binaries so every code path finds FFmpeg the same way. Optional ``stderr_sink``
    must be a seekable binary file. Pipes are drained with hard byte ceilings;
    oversized payloads fail without truncated success. Optional ``stdout_sink``
    receives at most ``stdout_limit`` bytes and returns ``result.stdout=None``.
    Failed commands read a bounded diagnostic prefix; successful sink callers
    inspect the sink themselves (``result.stderr`` is then ``None``).
    """
    from .engine_runtime_utils import _ffmpeg, _ffprobe
    from .bounded_process import run_bounded

    name = os.path.basename(cmd[0]).lower() if cmd else ""
    is_ffmpeg = name in {"ffmpeg", "ffmpeg.exe"}
    is_ffprobe = name in {"ffprobe", "ffprobe.exe"}
    if cmd and cmd[0] == "ffmpeg":
        cmd = [_ffmpeg(), *cmd[1:]]
    elif cmd and cmd[0] == "ffprobe":
        cmd = [_ffprobe(), *cmd[1:]]
    # Ensure output directory exists — find the last non-flag argument (the
    # output file), never considering cmd[0] (the binary itself).
    for arg in reversed(cmd[1:]):
        if not arg.startswith("-"):
            out_dir = os.path.dirname(arg)
            if out_dir:
                os.makedirs(out_dir, exist_ok=True)
            break
    output = cmd[-1] if cmd else ""
    staged = bool(cmd and _staging.is_staged_output(output))
    if staged and not is_ffmpeg and not is_ffprobe:
        from .errors import FFmpegNotFoundError

        try:
            is_ffmpeg = cmd[0] == _ffmpeg()
        except FFmpegNotFoundError:
            is_ffmpeg = False
    if is_ffmpeg or is_ffprobe:
        cmd = _offline_media_command(cmd, probe=is_ffprobe)
    cmd_str = " ".join(cmd)
    try:
        with contextlib.ExitStack() as lease:
            if is_ffmpeg:
                cmd, pass_fds = lease.enter_context(_staging.staged_ffmpeg_command(cmd, pass_fds))
            result = run_bounded(
                cmd,
                timeout=timeout,
                pass_fds=pass_fds,
                stderr_sink=stderr_sink,
                stdout_sink=stdout_sink,
                stdout_limit=stdout_limit,
            )
            if result.returncode != 0:
                if stderr_sink is not None:
                    stderr_sink.seek(0, os.SEEK_END)
                    stderr_sink.seek(max(0, stderr_sink.tell() - FFMPEG_STDERR_DIAGNOSTIC_BYTES))
                    result.stderr = stderr_sink.read(FFMPEG_STDERR_DIAGNOSTIC_BYTES).decode("utf-8", errors="replace")
                    stderr_sink.seek(0)
                raise ProcessingError(cmd_str, result.returncode, result.stderr)
    except subprocess.TimeoutExpired:
        raise ProcessingError(cmd_str, -1, "", reason=f"FFmpeg command timed out after {timeout}s") from None
    if is_ffmpeg and not staged and output != "-" and not output.startswith("pipe:") and os.path.isfile(output):
        _note_operation_write(output)
    return result


_REAL_RUN_COMMAND = _run_command


def _ambient_input_duration(args: list[str]) -> float | None:
    """Best-effort cached duration lookup for ambient MCP progress reporting."""
    from .engine_probe import probe

    for idx, arg in enumerate(args[:-1]):
        if arg == "-i":
            candidate = args[idx + 1]
            if isinstance(candidate, str) and os.path.isfile(candidate):
                with contextlib.suppress(Exception):
                    dur = probe(candidate).duration
                    if dur and dur > 0:
                        return float(dur)
    return None


def _run_ffmpeg(
    args: list[str], *, pass_fds: tuple[int, ...] = (), timeout: float | None = None
) -> subprocess.CompletedProcess[str]:
    """Run FFmpeg with raw args (resolved binary and ``-y`` are prepended)."""
    from .engine_runtime_utils import _ffmpeg
    from .limits import resolve_ffmpeg_timeout
    from .server_app import _PROGRESS_REPORTER

    if args and args[0] in {"ffmpeg", "ffprobe"}:
        raise ValueError("_run_ffmpeg takes raw FFmpeg arguments; use _run_command for full command lists")
    if not pass_fds and timeout is None:
        progress_cb = _PROGRESS_REPORTER.get()
        if progress_cb is not None:
            duration = _ambient_input_duration(args)
            if duration is not None:
                return _run_ffmpeg_with_progress(args, duration, progress_cb)
    effective_timeout = resolve_ffmpeg_timeout(timeout, default=DEFAULT_FFMPEG_TIMEOUT)
    cmd = _offline_media_command([_ffmpeg(), "-y", *args])

    try:
        with _staging.staged_ffmpeg_command(cmd, pass_fds) as (cmd, pass_fds):
            from .bounded_process import run_bounded

            proc = run_bounded(cmd, timeout=effective_timeout, pass_fds=pass_fds)
            if proc.returncode != 0:
                raise parse_ffmpeg_error(proc.stderr, command=cmd)
    except subprocess.TimeoutExpired as e:
        raise ProcessingError(
            " ".join(cmd), -1, "", reason=f"FFmpeg command timed out after {effective_timeout}s"
        ) from e
    if args and not _staging.is_staged_output(args[-1]) and os.path.isfile(args[-1]):
        _note_operation_write(args[-1])
    return proc


def _run_ffmpeg_bytes(args: list[str]) -> bytes:
    """Run FFmpeg with a binary ``pipe:1`` output and return its bytes.

    Derived artifact encoders use this no-path sink so FFmpeg never opens an
    output filename and therefore cannot follow a planted or swap-time symlink.
    Callers must include an explicit pipe muxer/codec and ``pipe:1`` output.
    """

    from .engine_runtime_utils import _ffmpeg
    from .limits import resolve_ffmpeg_timeout

    if not args or args[-1] != "pipe:1":
        raise MCPVideoError(
            "binary FFmpeg output must target pipe:1",
            error_type="validation_error",
            code="invalid_ffmpeg_pipe",
        )
    cmd = _offline_media_command([_ffmpeg(), "-y", *args])
    effective_timeout = resolve_ffmpeg_timeout(default=DEFAULT_FFMPEG_TIMEOUT)
    try:
        from .bounded_process import run_bounded

        proc = run_bounded(cmd, timeout=effective_timeout, text=False, stdout_limit=MAX_FFMPEG_PIPE_BYTES)
    except subprocess.TimeoutExpired as exc:
        raise ProcessingError(
            " ".join(cmd),
            -1,
            "",
            reason=f"FFmpeg command timed out after {effective_timeout}s",
        ) from exc
    stderr = proc.stderr.decode("utf-8", errors="replace")
    if proc.returncode != 0:
        raise parse_ffmpeg_error(stderr, command=cmd)
    return proc.stdout


def _run_ffmpeg_sink(
    args: list[str],
    sink: Any,
    *,
    pre_args: Sequence[str] = (),
) -> str:
    """Stream FFmpeg binary ``pipe:1`` stdout into ``sink`` without buffering the full output."""
    from .engine_runtime_utils import _ffmpeg
    from .limits import resolve_ffmpeg_timeout

    if not args or args[-1] != "pipe:1":
        raise MCPVideoError(
            "binary FFmpeg output must target pipe:1",
            error_type="validation_error",
            code="invalid_ffmpeg_pipe",
        )
    cmd = _offline_media_command([_ffmpeg(), "-y", *pre_args, *args])
    effective_timeout = resolve_ffmpeg_timeout(default=DEFAULT_FFMPEG_TIMEOUT)
    try:
        from .bounded_process import run_bounded

        proc = run_bounded(
            cmd,
            timeout=effective_timeout,
            text=False,
            stdout_sink=sink,
            stdout_limit=MAX_FFMPEG_PIPE_BYTES,
        )
    except subprocess.TimeoutExpired as exc:
        raise ProcessingError(
            " ".join(cmd),
            -1,
            "",
            reason=f"FFmpeg command timed out after {effective_timeout}s",
        ) from exc
    stderr = proc.stderr.decode("utf-8", errors="replace")
    if proc.returncode != 0:
        raise parse_ffmpeg_error(stderr, command=cmd)
    return stderr


def _parse_ffmpeg_time(time_str: str) -> float:
    """Parse FFmpeg time= value (HH:MM:SS.xx) to seconds."""
    m = re.match(r"(\d+):(\d+):(\d+)\.(\d+)", time_str)
    if not m:
        return 0.0
    frac = m.group(4)
    return int(m.group(1)) * 3600 + int(m.group(2)) * 60 + int(m.group(3)) + int(frac) / (10 ** len(frac))


def _hex64(value: str) -> bool:
    return len(value) == 64 and all(character in "0123456789abcdef" for character in value)


def _hex_digest(value: str) -> bool:
    """A hash in hex, in the length of the one Kinocut asks a hash muxer for: md5 or sha256."""
    return len(value) in (32, 64) and all(character in "0123456789abcdef" for character in value)


def _side_data_tail(tail: list[str]) -> bool:
    """Return whether the fields after a version 2 hash line are exactly the coded side data FFmpeg prints.

    FFmpeg 9 writes ``S=<count>`` and then a size and a hash per element when a packet carries coded
    side data, for example audio with ReplayGain tags or video packets copied out of an MPEG-TS.
    Each hash describes the side data, not the stream or the frame, and is the same on every line
    that carries the same values.
    """
    if not tail:
        return True
    count = tail[0].removeprefix("S=")
    if not tail[0].startswith("S=") or not _decimal(count) or len(tail) != 1 + 2 * int(count):
        return False
    return all(_decimal(size) and _hex_digest(digest) for size, digest in zip(tail[1::2], tail[2::2], strict=True))


def _decimal(value: str) -> bool:
    """Return whether a value is a number FFmpeg could have printed.

    ``str.isdigit`` alone also accepts characters such as ``²``, which ``int`` then refuses.
    """
    return value.isascii() and value.isdigit()


def _parse_stream_hashes(stdout: str) -> list[str]:
    """Normalize ffmpeg ``-f streamhash`` lines into ``sha256:`` tokens, in order.

    Version 1, the default up to FFmpeg 8, writes ``0,a,SHA256=<hex>`` per stream. Version 2, FFmpeg 9's
    default, names the algorithm once in a ``#hash: SHA256`` header and writes ``0, <size>, <hex>``, then
    appends the coded side data a stream carries. Both versions are read for the stream hash itself,
    which is never the last field of a line that has side data. A line of any other shape yields no
    hash, so the caller fails closed.
    """
    lines = stdout.splitlines()
    header_hash = next((line.split(":", 1)[1].strip().upper() for line in lines if line.startswith("#hash:")), "")
    hashes: list[str] = []
    for line in lines:
        if not line or line.startswith("#"):
            continue
        fields = [field.strip() for field in line.split(",")]
        if header_hash:
            if len(fields) < 3 or not fields[0].isdigit() or not fields[1].isdigit() or not _side_data_tail(fields[3:]):
                continue
            algorithm, value = header_hash, fields[2].lower()
        else:
            if len(fields) != 3 or not fields[0].isdigit():
                continue
            name, separator, value = fields[2].partition("=")
            if not separator:
                continue
            algorithm, value = name.upper(), value.strip().lower()
        if algorithm == "SHA256" and _hex64(value):
            hashes.append("sha256:" + value)
    return hashes


def _run_ffmpeg_with_progress(
    args: list[str],
    estimated_duration: float | None = None,
    on_progress: Callable[[float], None] | None = None,
) -> subprocess.CompletedProcess[str]:
    """Run FFmpeg with real-time progress reporting.

    Parses FFmpeg stderr for time= output and calls on_progress(percent).
    Falls back to _run_ffmpeg if estimated_duration is not provided.
    """
    from .engine_runtime_utils import _ffmpeg

    if estimated_duration is None or estimated_duration <= 0 or on_progress is None:
        return _run_ffmpeg(args)

    from .ffmpeg_progress import run_progress

    command = _offline_media_command([_ffmpeg(), "-y", *args])
    with _staging.staged_ffmpeg_command(command) as (cmd, pass_fds):
        result = run_progress(
            cmd,
            estimated_duration,
            on_progress,
            _parse_ffmpeg_time,
            pass_fds=pass_fds,
            default_timeout=DEFAULT_FFMPEG_TIMEOUT,
        )
    if args and not _staging.is_staged_output(args[-1]) and os.path.isfile(args[-1]):
        _note_operation_write(args[-1])
    return result


def _video_codec_args(
    video_codec: str | None,
    *,
    crf: int | None,
    preset: str | None,
    allow_encoder_fallback: bool | None,
    fallback_encoder: str | None,
    encoder_out: dict[str, str | None] | None,
) -> list[str]:
    """Resolve video encoder contract (with fallback when available) and return FFmpeg flags."""
    if video_codec is None:
        return []
    from .encoder_contract import (
        default_fallback_for_encoder,
        encoder_quality_args,
        resolve_encoder_with_fallback,
        resolve_hw_video_selection,
    )
    from .engine_runtime_utils import _ffmpeg
    from .errors import FFmpegNotFoundError

    resolved_codec: str | None = video_codec
    if video_codec != "copy":
        try:
            _ffmpeg()
        except FFmpegNotFoundError:
            resolved_codec = "libx264" if video_codec == "auto_hw" else video_codec
            if encoder_out is not None:
                encoder_out.update(
                    {"requested_encoder": video_codec, "actual_encoder": resolved_codec, "fallback_reason": None}
                )
        else:
            hw_selection = resolve_hw_video_selection(video_codec)
            if hw_selection is not None:
                selection = hw_selection
            else:
                default_fb, default_allow = default_fallback_for_encoder(video_codec)
                fb = fallback_encoder if fallback_encoder is not None else default_fb
                allow = allow_encoder_fallback if allow_encoder_fallback is not None else default_allow
                selection = resolve_encoder_with_fallback(video_codec, fallback_encoder=fb, allow_fallback=allow)
            resolved_codec = selection.actual_encoder
            if encoder_out is not None:
                encoder_out.update(selection.to_metadata())
    elif encoder_out is not None:
        encoder_out.update({"requested_encoder": "copy", "actual_encoder": "copy", "fallback_reason": None})

    if resolved_codec is None:
        return []
    args = ["-c:v", resolved_codec]
    if resolved_codec != "copy":
        args.extend(encoder_quality_args(resolved_codec, crf=crf, preset=preset))
    return args


def _append_audio_and_output_args(
    cmd: list[str],
    *,
    output_path: str,
    audio_codec: str | None,
    audio_bitrate: str | None,
    extra: list[str] | None,
    movflags: bool,
) -> list[str]:
    """Append audio codec, extra flags, container movflags, and output path."""
    from .defaults import DEFAULT_AUDIO_BITRATE
    from .engine_runtime_utils import _movflags_args

    if audio_codec is not None:
        cmd.extend(["-c:a", audio_codec])
        if audio_codec == "aac":
            if not extra or "-aac_tns" not in extra:
                cmd.extend(["-aac_tns", "0"])
            cmd.extend(["-b:a", audio_bitrate or DEFAULT_AUDIO_BITRATE])
    if extra:
        cmd.extend(extra)
    if movflags:
        cmd.extend(_movflags_args(output_path))
    cmd.append(output_path)
    return cmd


def _build_ffmpeg_cmd(
    *inputs: str,
    output_path: str,
    video_codec: str | None = "libx264",
    video_filter: str | None = None,
    audio_codec: str | None = "aac",
    audio_filter: str | None = None,
    audio_bitrate: str | None = None,
    crf: int | None = None,
    preset: str | None = None,
    extra: list[str] | None = None,
    movflags: bool = True,
    allow_encoder_fallback: bool | None = None,
    fallback_encoder: str | None = None,
    encoder_out: dict[str, str | None] | None = None,
) -> list[str]:
    """Build a standard FFmpeg argument list for video encoding.

    Eliminates the repeated construction of::

        ["-i", input, "-c:v", "libx264", *_quality_args(),
         "-c:a", "aac", "-b:a", DEFAULT_AUDIO_BITRATE,
         *_movflags_args(output), output]

    found across 15+ engine functions.

    Args:
        *inputs: Input file paths. Each becomes a separate ``-i`` argument.
        output_path: Output file path.
        video_codec: Video codec (e.g. ``libx264``, ``copy``, ``prores_ks``).
                     Use ``None`` to omit ``-c:v`` entirely.
        video_filter: Video filter string. Adds ``-vf`` flag.
        audio_codec: Audio codec (e.g. ``aac``, ``copy``, ``pcm_s16le``).
                     Use ``None`` to omit ``-c:a`` entirely.
        audio_filter: Audio filter string. Adds ``-af`` flag.
        audio_bitrate: Audio bitrate (e.g. ``128k``). Defaults to
                       ``DEFAULT_AUDIO_BITRATE`` when ``audio_codec == "aac"``.
        crf: Constant Rate Factor. Passed to ``_quality_args()``.
        preset: Encoding preset. Passed to ``_quality_args()``.
        extra: Extra arguments inserted before movflags/output.
        movflags: Whether to append ``-movflags +faststart`` for mp4/mov.
        allow_encoder_fallback: Optional override for encoder fallback policy.
        fallback_encoder: Optional fallback video encoder override.
        encoder_out: Optional dict updated with resolved encoder contract metadata.
    """
    from .encoder_contract import resolve_hdr_10bit_conversion

    video_filter, resolved_extra, hdr_codec = resolve_hdr_10bit_conversion(inputs, video_codec, video_filter, extra)
    if hdr_codec is not None:
        video_codec = hdr_codec
    cmd: list[str] = [arg for inp in inputs for arg in ("-i", inp)]
    if video_filter is not None:
        cmd.extend(["-vf", video_filter])
    if audio_filter is not None:
        cmd.extend(["-af", audio_filter])
    codec_args = _video_codec_args(
        video_codec,
        crf=crf,
        preset=preset,
        allow_encoder_fallback=allow_encoder_fallback,
        fallback_encoder=fallback_encoder,
        encoder_out=encoder_out,
    )
    cmd.extend(codec_args)
    return _append_audio_and_output_args(
        cmd,
        output_path=output_path,
        audio_codec=audio_codec,
        audio_bitrate=audio_bitrate,
        extra=resolved_extra or None,
        movflags=movflags,
    )


def _sanitize_ffmpeg_number(value: Any, name: str) -> float:
    """Ensure a value is numeric and finite before FFmpeg interpolation. Returns float(value)."""
    if isinstance(value, bool):
        raise MCPVideoError(f"{name} must be numeric", error_type="validation_error", code="invalid_parameter")
    try:
        result = float(value)
    except (TypeError, ValueError, OverflowError):
        raise MCPVideoError(
            f"Invalid {name}: expected number, got {rejected_value(value)}",
            error_type="validation_error",
            code="invalid_parameter",
        ) from None
    if not math.isfinite(result):
        raise MCPVideoError(
            f"Invalid {name}: must be a finite number, got {result}",
            error_type="validation_error",
            code="invalid_parameter",
        )
    return result


def _format_ffmpeg_number(value: Any) -> str:
    """Format a finite number for FFmpeg interpolation (integers stay bare).

    Single source of truth for the byte-identical formatter previously copied
    into the compositor modules (``_num`` / ``_fmt_num``). Fails closed on a
    non-finite / non-numeric value via ``_sanitize_ffmpeg_number``.
    """
    number = _sanitize_ffmpeg_number(value, "ffmpeg number")
    if number.is_integer():
        return str(int(number))
    return f"{number:.6f}".rstrip("0").rstrip(".")


def _escape_ffmpeg_filter_value(value: str) -> str:
    """Escape special characters for FFmpeg filter expressions (subtitles, drawtext, etc.).

    This applies a single escaping pass, which is correct for values that reach the
    filter already quoted (``lut3d=file='...'``) and for scalars such as numbers,
    colours and font *names*. Unquoted filesystem paths need
    ``_escape_ffmpeg_filter_path`` instead — see the note there.
    """
    return (
        value.replace("\\", "\\\\")
        .replace("'", "'\\''")
        .replace(":", "\\:")
        .replace("[", "\\[")
        .replace("]", "\\]")
        .replace(";", "\\;")
        .replace(",", "\\,")
        .replace("=", "\\=")
    )


_WINDOWS_FILTER_PATH_RE = re.compile(r"^(?:[A-Za-z]:[\\/]{1,2}|\\\\)")


def _escape_ffmpeg_filter_path(value: str) -> str:
    """Escape a filesystem path used as an FFmpeg filter option value.

    Two shapes, two strategies — both verified against a real ``subtitles=``
    burn-in (ffmpeg 7.x, 2026-08-31), because every rule here was learned from
    an actual decoder failure, not from the docs:

    **Windows-style paths** (drive-letter or UNC prefix) stay *unquoted* with
    double-escaped colons and forward-slashed separators: ``C:\\dir\\subs.ass``
    becomes ``C\\\\:/dir/subs.ass``. Unquoted is what the two-parser reality
    requires here — the drive-letter colon must survive BOTH the filtergraph
    parser and the filter's own option parser, and quoting does not protect a
    colon from the option parser.

    **POSIX-style paths** are emitted *quoted* with a single escaping pass:
    ``'/tmp/a\\ b,x.ass'``-style output produced by wrapping
    :func:`_escape_ffmpeg_filter_value` in single quotes. Empirically the
    quoted single-pass form is the only strategy that lets literal
    backslashes and the filtergraph metacharacters ``, ; [ ] =`` reach the
    filter intact; every doubled-backslash variant tested fails one parser
    or the other, and the pre-quote unquoted form corrupted legal POSIX
    filenames (``/tmp/a\\b.ass`` opened as ``/tmp/a/b.ass``) and passed
    ``, ; [ ]`` through raw, splitting the filtergraph.

    Known limitation (fails under every strategy, including all historical
    ones — not a regression): a filename containing an apostrophe cannot be
    passed through this seam; FFmpeg's two quote-processing layers eat it in
    every quoting/escaping combination we tested.
    """
    if _WINDOWS_FILTER_PATH_RE.match(value):
        return value.replace("\\", "/").replace(":", "\\\\:")
    return f"'{_escape_ffmpeg_filter_value(value)}'"


def _parse_positive_duration(data: Any) -> float | None:
    raw = data.get("format", {}).get("duration") if isinstance(data, dict) else None
    try:
        value = float(raw) if raw is not None else math.nan
    except (TypeError, ValueError):
        return None
    return value if math.isfinite(value) and value >= 0 else None


def _get_video_duration(video_path: str, *, pass_fds: tuple[int, ...] = ()) -> float:
    """Get video duration using cached ffprobe JSON when safe, else direct ffprobe."""
    if not pass_fds and _ffprobe_cache_allowed():
        cache_key = _ffprobe_json_cache_key(video_path, False)
        if cache_key is not None:
            with _FFPROBE_JSON_CACHE_LOCK:
                cached = _FFPROBE_JSON_CACHE.get(cache_key)
                if cached is not None:
                    _FFPROBE_JSON_CACHE.move_to_end(cache_key)
            if cached is not None and (dur := _parse_positive_duration(cached)) is not None:
                return dur
    cmd = [
        "ffprobe",
        "-v",
        "error",
        "-show_entries",
        "format=duration",
        "-of",
        "default=noprint_wrappers=1:nokey=1",
        video_path,
    ]
    result = _run_command(cmd, pass_fds=pass_fds) if pass_fds else _run_command(cmd)
    stdout = result.stdout.strip()
    if not stdout:
        raise ProcessingError(" ".join(cmd), result.returncode, result.stderr)
    try:
        return float(stdout)
    except ValueError:
        raise ProcessingError(
            " ".join(cmd),
            result.returncode,
            stdout,
            reason="the duration probe did not return a number",
        ) from None


_FFPROBE_JSON_CACHE_MAX_ENTRIES = 256
_FFPROBE_JSON_CACHE_LOCK = threading.Lock()
_FFPROBE_JSON_CACHE: OrderedDict[tuple[Any, ...], dict[str, Any]] = OrderedDict()


def _clear_ffprobe_json_cache() -> None:
    """Clear the process-local ffprobe JSON cache."""
    with _FFPROBE_JSON_CACHE_LOCK:
        _FFPROBE_JSON_CACHE.clear()


def _ffprobe_cache_allowed() -> bool:
    from . import bounded_process as _bp, engine_runtime_utils as _eru

    return (
        _run_command is _REAL_RUN_COMMAND
        and _eru._ffprobe is _eru._REAL_FFPROBE_FN
        and _bp.run_bounded is _eru._REAL_RUN_BOUNDED
        and _bp.ProcessTree is _eru._REAL_PROCESS_TREE
    )


def _ffprobe_json_cache_key(path: str, count_frames: bool) -> tuple[Any, ...] | None:
    if not path or "\x00" in path or not _ffprobe_cache_allowed():
        return None
    from . import engine_runtime_utils as _eru

    try:
        ffprobe_bin = _eru._ffprobe()
        resolved = os.path.realpath(path)
        st = os.stat(resolved)
    except (MCPVideoError, OSError):
        return None
    if not _stat.S_ISREG(st.st_mode):
        return None
    return (
        ffprobe_bin,
        os.path.normcase(resolved),
        st.st_dev,
        st.st_ino,
        st.st_size,
        st.st_mtime_ns,
        st.st_ctime_ns,
        count_frames,
    )


def _run_ffprobe_json(
    path: str,
    *,
    pass_fds: tuple[int, ...] = (),
    count_frames: bool = False,
    timeout: int | None = None,
) -> dict[str, Any]:
    """Run ffprobe returning full JSON (format + streams)."""
    import json as _json

    cache_key = None if pass_fds else _ffprobe_json_cache_key(path, count_frames)
    if cache_key is not None:
        with _FFPROBE_JSON_CACHE_LOCK:
            cached = _FFPROBE_JSON_CACHE.get(cache_key)
            if cached is not None:
                _FFPROBE_JSON_CACHE.move_to_end(cache_key)
                return copy.deepcopy(cached)

    cmd = [
        "ffprobe",
        "-v",
        "quiet",
        "-print_format",
        "json",
        "-show_format",
        "-show_streams",
    ]
    if count_frames:
        cmd.append("-count_frames")
    cmd.append(path)
    effective_timeout = FFPROBE_TIMEOUT if timeout is None else timeout
    result = (
        _run_command(cmd, timeout=effective_timeout, pass_fds=pass_fds)
        if pass_fds
        else _run_command(cmd, timeout=effective_timeout)
    )
    try:
        data = _json.loads(result.stdout)
    except _json.JSONDecodeError as e:
        raise ProcessingError(
            " ".join(cmd), result.returncode, "", reason=f"Invalid JSON from ffprobe: {exception_kind(e)}"
        ) from None
    if cache_key is not None and isinstance(data, dict) and _ffprobe_json_cache_key(path, count_frames) == cache_key:
        with _FFPROBE_JSON_CACHE_LOCK:
            _FFPROBE_JSON_CACHE[cache_key] = copy.deepcopy(data)
            _FFPROBE_JSON_CACHE.move_to_end(cache_key)
            while len(_FFPROBE_JSON_CACHE) > _FFPROBE_JSON_CACHE_MAX_ENTRIES:
                _FFPROBE_JSON_CACHE.popitem(last=False)
    return data


def _seconds_to_srt_time(seconds: float) -> str:
    """Convert seconds to SRT time format HH:MM:SS,mmm."""
    seconds = max(0.0, float(seconds))
    hours = int(seconds // 3600)
    minutes = int((seconds % 3600) // 60)
    secs = int(seconds % 60)
    millis = int((seconds % 1) * 1000)
    return f"{hours:02d}:{minutes:02d}:{secs:02d},{millis:03d}"
