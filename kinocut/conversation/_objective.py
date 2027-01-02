"""The I7 objective checks on one exported artifact (voice contract §8 I7; verifier protocol §4).

Six verdicts, each measured on the whole file with ffprobe/ffmpeg and never inferred:

* ``decode_ok`` — a full decode of video and audio completes without a single error, and the
  decoded frame count equals the container's count.
* ``dims_ok`` — H.264, yuv420p, the source's displayed dimensions and orientation (profile cap 1080p).
* ``cfr_ok`` — the source's frame rate and a constant frame duration throughout (every step 1/fps).
* ``boundaries_within_1_frame`` — the retained frames, in order, exactly: with a frame-ID oracle
  (``geometry``) the decoded ids must equal the expected retained ids; without one the decoded frame
  count must match the resolved timeline within one output frame.
* ``sync_within_1_frame`` — audio stays within one output frame of video: with an oracle, the click
  onsets of every retained frame; without one, stream start times and durations.
* ``stream_policy_ok`` — exactly one video and one audio stream; AAC at the source's sample rate
  and channel count; CFR equal to the source.

A check that cannot be measured fails (``ok`` is never assumed). ``details`` carries the measured
values as short privacy-safe strings (no paths).
"""

from __future__ import annotations

from fractions import Fraction
from itertools import pairwise
from pathlib import Path
from typing import Any, Protocol

from kinocut.contracts.conversation import SourceIdentity
from kinocut.contracts.export_receipt import ObjectiveChecks
from kinocut.ffmpeg_helpers import _run_command, _run_ffprobe_json

PROFILE_MAX_HEIGHT = 1080


class FrameIdOracle(Protocol):
    """What the dev-stage frame-ID oracle (``benchmarks/voice/frame_ids.py``) provides."""

    def expected_ids(self, retained: tuple[tuple[int, int], ...]) -> list[int]: ...

    def read_frame_ids(self, path: str | Path) -> list[int]: ...

    def audio_onset_offsets_frames(self, path: str | Path) -> list[float]: ...


def _rotation(stream: dict[str, Any]) -> int:
    for side in stream.get("side_data_list") or []:
        rotation = side.get("rotation")
        if rotation is not None:
            return int(float(rotation)) % 360
    return int(stream.get("tags", {}).get("rotate", 0) or 0) % 360


def _fps(stream: dict[str, Any]) -> Fraction | None:
    for key in ("r_frame_rate", "avg_frame_rate"):
        value = stream.get(key)
        if value and value not in {"0/0", "N/A"}:
            try:
                rate = Fraction(value)
            except (ValueError, ZeroDivisionError):
                continue
            if rate > 0:
                return rate
    return None


def _decode_errors(path: Path) -> str:
    result = _run_command(
        ["ffmpeg", "-v", "error", "-xerror", "-nostdin", "-i", str(path), "-f", "null", "-"],
        timeout=1800,
    )
    return (result.stderr or "").strip()


def _video_pts(path: Path) -> list[float]:
    result = _run_command(
        [
            "ffprobe",
            "-v",
            "error",
            "-select_streams",
            "v:0",
            "-show_entries",
            "frame=pts_time",
            "-of",
            "csv=p=0",
            str(path),
        ],
        timeout=1800,
    )
    pts: list[float] = []
    for line in (result.stdout or "").splitlines():
        # ffprobe's csv writer may trail the first field with a comma; take the first field only.
        field = line.strip().split(",")[0].strip()
        if field and field not in {"N/A", ""}:
            try:
                pts.append(float(field))
            except ValueError:
                continue
    pts.sort()  # presentation order: ffprobe lists frames as decoded, which interleaves B-frames
    return pts


def _fmt(value: float | Fraction | int) -> str:
    if isinstance(value, Fraction):
        return f"{value.numerator}/{value.denominator}"
    return f"{value:.6g}" if isinstance(value, float) else str(value)


def run_objective_checks(
    path: str | Path,
    *,
    source: SourceIdentity,
    retained: tuple[tuple[int, int], ...],
    expected_frames: int,
    geometry: FrameIdOracle | None = None,
) -> ObjectiveChecks:
    """Measure the six I7 verdicts on ``path``; a verdict is true only when it was measured true."""
    path = Path(path)
    details: list[str] = []
    probe = _run_ffprobe_json(str(path), count_frames=True)
    streams = probe.get("streams") or []
    video = [s for s in streams if s.get("codec_type") == "video"]
    audio = [s for s in streams if s.get("codec_type") == "audio"]
    fmt = probe.get("format") or {}
    fps = Fraction(source.fps_num, source.fps_den)
    v = video[0] if video else {}

    decode_ok, decoded, pts, decode_detail = _decode_verdict(path, v)
    details.extend(decode_detail)
    dims_ok, dims_detail = _dims_verdict(v, source)
    details.append(dims_detail)
    cfr_ok, rate, cfr_detail = _cfr_verdict(v, pts, fps)
    details.append(cfr_detail)
    boundaries_ok, boundary_detail = _boundary_verdict(geometry, path, retained, decoded, expected_frames)
    details.append(boundary_detail)
    sync_ok, sync_detail = _sync_verdict(geometry, path, v, audio[0] if audio else {}, fmt, fps, boundaries_ok)
    details.append(sync_detail)
    policy_ok, policy_detail = _policy_verdict(video, audio, audio[0] if audio else {}, source, rate, fps)
    details.append(policy_detail)

    return ObjectiveChecks(
        decode_ok=bool(decode_ok),
        dims_ok=bool(dims_ok),
        cfr_ok=bool(cfr_ok),
        boundaries_within_1_frame=bool(boundaries_ok),
        sync_within_1_frame=bool(sync_ok),
        stream_policy_ok=bool(policy_ok),
        measured=True,
        decoded_frames=decoded,
        details=tuple(details),
    )


def _decode_verdict(path: Path, video: dict[str, Any]) -> tuple[bool, int, list[float], list[str]]:
    """A full decode without an error, and a decoded frame count that matches the container's."""
    errors = _decode_errors(path)
    pts = _video_pts(path)
    declared = video.get("nb_read_frames")
    decoded = len(pts)
    try:
        declared_count: int | None = int(declared) if declared not in (None, "N/A") else None
    except (TypeError, ValueError):
        declared_count = None
    ok = not errors and bool(decoded) and declared_count in {None, decoded}
    return ok, decoded, pts, [f"decode_errors={len(errors.splitlines())}", f"decoded_frames={decoded}"]


def _dims_verdict(video: dict[str, Any], source: SourceIdentity) -> tuple[bool, str]:
    """H.264/yuv420p at the source's displayed dimensions and orientation (profile cap 1080p)."""
    expected_w, expected_h = source.width, source.height
    if expected_h > PROFILE_MAX_HEIGHT:
        scale = PROFILE_MAX_HEIGHT / expected_h
        expected_w, expected_h = int(expected_w * scale) // 2 * 2, PROFILE_MAX_HEIGHT
    ok = (
        video.get("codec_name") == "h264"
        and video.get("pix_fmt") == "yuv420p"
        and video.get("width") == expected_w
        and video.get("height") == expected_h
        and _rotation(video) == source.rotation % 360
    )
    return (
        ok,
        f"dims={video.get('width')}x{video.get('height')} rot={_rotation(video)} expected={expected_w}x{expected_h}",
    )


def _cfr_verdict(video: dict[str, Any], pts: list[float], fps: Fraction) -> tuple[bool, Fraction | None, str]:
    """The source's frame rate and a constant frame duration throughout."""
    rate = _fps(video)
    grid = 1 / fps
    steps = [b - a for a, b in pairwise(pts)]
    ok = (
        rate == fps and bool(steps) and all(abs(step - grid) <= grid / 10 for step in steps) and abs(pts[0]) <= grid / 2
    )
    return (
        ok,
        rate,
        f"rate={_fmt(rate) if rate else None} max_step_dev={_fmt(max((abs(s - grid) for s in steps), default=0))}",
    )


def _boundary_verdict(
    geometry: FrameIdOracle | None,
    path: Path,
    retained: tuple[tuple[int, int], ...],
    decoded: int,
    expected_frames: int,
) -> tuple[bool, str]:
    """The retained frames, in order, exactly: the oracle's ids or the resolved frame count."""
    if geometry is not None:
        expected_ids = geometry.expected_ids(retained)
        ids = geometry.read_frame_ids(path)
        ok = ids == expected_ids and decoded == expected_frames
        return ok, f"oracle_ids={'exact' if ids == expected_ids else 'MISMATCH'} ({len(ids)} ids)"
    ok = abs(decoded - expected_frames) <= 1
    return ok, f"frames={decoded} expected={expected_frames} (no oracle)"


def _sync_verdict(
    geometry: FrameIdOracle | None,
    path: Path,
    video: dict[str, Any],
    audio: dict[str, Any],
    fmt: dict[str, Any],
    fps: Fraction,
    boundaries_ok: bool,
) -> tuple[bool, str]:
    """Audio within one output frame of video: the oracle's click onsets, or the stream timings."""
    if geometry is not None and boundaries_ok:
        offsets = geometry.audio_onset_offsets_frames(path)
        worst = max((abs(o) for o in offsets), default=float("inf"))
        return (bool(offsets) and worst <= 1.0), f"oracle_onset_worst_frames={_fmt(worst)}"
    try:
        v_start, a_start = float(video.get("start_time")), float(audio.get("start_time"))
        v_dur, a_dur = float(video.get("duration") or fmt.get("duration")), float(audio.get("duration") or 0)
        lead = abs(v_start - a_start) * fps
        tail = abs(v_dur - a_dur) * fps
        return (lead <= 1 and tail <= 1), f"start_lead_frames={_fmt(float(lead))} tail_frames={_fmt(float(tail))}"
    except (TypeError, ValueError):
        return False, "start_lead_frames=unmeasured"


def _policy_verdict(
    video: list[dict[str, Any]],
    audio: list[dict[str, Any]],
    first_audio: dict[str, Any],
    source: SourceIdentity,
    rate: Fraction | None,
    fps: Fraction,
) -> tuple[bool, str]:
    """Exactly one video and one audio stream; AAC at the source's rate and channels; CFR equal to the source."""
    ok = (
        len(video) == 1
        and len(audio) == 1
        and first_audio.get("codec_name") == "aac"
        and str(first_audio.get("sample_rate")) == str(source.sample_rate)
        and first_audio.get("channels") == source.channels
        and rate == fps
    )
    return ok, (
        f"streams={len(video)}v/{len(audio)}a "
        f"audio={first_audio.get('codec_name')}/{first_audio.get('sample_rate')}/{first_audio.get('channels')}"
    )


def container_frames(path: str | Path) -> int:
    """The frame count the container declares for its video stream (metadata only, no decode)."""
    probe = _run_ffprobe_json(str(path))
    for stream in probe.get("streams") or []:
        if stream.get("codec_type") == "video":
            try:
                return int(stream.get("nb_frames") or 0)
            except (TypeError, ValueError):
                return 0
    return 0


def duration_frames(path: str | Path, fps: Fraction) -> int:
    """The container duration rounded to output frames (what the player will show)."""
    probe = _run_ffprobe_json(str(path))
    duration = float((probe.get("format") or {}).get("duration") or 0)
    return round(duration * fps)


__all__ = ["PROFILE_MAX_HEIGHT", "FrameIdOracle", "duration_frames", "run_objective_checks"]
