"""Visual design quality guardrails for video output.

Automated quality checks similar to code linting, but for video/visual output.
"""

from __future__ import annotations

import json
import logging
import math
import subprocess
from pathlib import Path
from typing import Any

from .engine_runtime_utils import _ffmpeg
from .ffmpeg_helpers import _validate_input_path
from .errors import MCPVideoError
from .defaults import (
    DEFAULT_QUALITY_GATE_SCORE,
    DEFAULT_QUALITY_MOTION_FILTER,
    DEFAULT_QUALITY_SIGNALSTATS_FALLBACK_PIXEL_FORMATS,
    QUALITY_SIGNALSTATS_CACHE_MAX_ENTRIES,
)
from .limits import QUALITY_GUARDRAILS_TIMEOUT
from .quality_lavfi import frame_tags_command, movie_source
from .quality_signal_reader import read_signalstats, read_ffmpeg_signalstats
from .quality_source import QualitySourceMixin
from .quality_guardrail_checks import QualityChecksMixin
from .quality_guardrail_types import QualityReport, _diagnostic
from .quality_profiles import (
    DEFAULT_QUALITY_PROFILE,
    QUALITY_PROFILES,
    VISUAL_PROFILE_CHECKS,
    QualityProfile,
    resolve_quality_profile,
)

logger = logging.getLogger(__name__)

# Value of `details.reason` on an audio_levels report that failed because the
# video has no audio stream at all (as opposed to measurable-but-bad audio).
NO_AUDIO_STREAM_REASON = "no_audio_stream"


class VisualQualityGuardrails(QualityChecksMixin, QualitySourceMixin):
    """Automated visual quality checks for video output."""

    # Quality thresholds
    BRIGHTNESS_MIN = 16  # Avoid crushed blacks
    BRIGHTNESS_MAX = 235  # Avoid blown highlights
    BRIGHTNESS_TARGET_MIN = 40
    BRIGHTNESS_TARGET_MAX = 200

    CONTRAST_MIN = 20  # Avoid flat images
    CONTRAST_MAX = 100  # Avoid excessive contrast

    SATURATION_MIN = 10  # Avoid desaturation
    SATURATION_MAX = 120  # Avoid oversaturation

    AUDIO_LUFS_TARGET = -16  # YouTube standard
    AUDIO_LUFS_MIN = -20
    AUDIO_LUFS_MAX = -12
    AUDIO_TRUE_PEAK_MAX = -1  # dBTP

    # Temporal-motion thresholds (issue #10): detect low-motion "slideshow"
    # output that is technically clean but visually frozen.
    #
    # Metric: per-frame-pair temporal motion = mean luma (YAVG, 0-255) of the
    # absolute inter-frame difference (FFmpeg ``tblend=all_mode=difference``).
    # A frame pair below MOTION_STATIC_FRAME_FLOOR is "near-static". If the
    # fraction of near-static frame pairs reaches MOTION_STATIC_FRACTION_MAX,
    # the clip is flagged as slideshow-like / insufficient temporal motion.
    #
    # Calibration (320x240, 30fps synthetic fixtures): frozen clip -> static
    # fraction 1.00; hard-cut slideshow -> ~0.98 (motion only at the cuts);
    # genuinely moving / calm-but-real drift -> 0.00. The 0.90 cutoff leaves a
    # wide margin on both sides, so a deliberately calm shot is not a false
    # positive while a frozen export is caught.
    MOTION_STATIC_FRAME_FLOOR = 0.35  # YAVG diff units below which a pair is near-static
    MOTION_STATIC_FRACTION_MAX = 0.90  # >= this fraction of near-static pairs => slideshow-like

    _SIGNALSTATS_ALL_TAGS = (
        "lavfi.signalstats.YAVG,lavfi.signalstats.YHIGH,lavfi.signalstats.YLOW,"
        "lavfi.signalstats.YMAX,lavfi.signalstats.YMIN,lavfi.signalstats.SATAVG,"
        "lavfi.signalstats.UAVG,lavfi.signalstats.VAVG"
    )

    # Class-level default so the camera-footage behaviour holds for any instance.
    profile: QualityProfile = QUALITY_PROFILES[DEFAULT_QUALITY_PROFILE]

    def __init__(self, max_analyze_seconds: float | None = None, profile: str | None = None) -> None:
        self.max_analyze_seconds = max_analyze_seconds
        if profile is not None and profile != DEFAULT_QUALITY_PROFILE:
            self.profile = resolve_quality_profile(profile)
            self.BRIGHTNESS_TARGET_MIN = self.profile.brightness.target_min
            self.BRIGHTNESS_TARGET_MAX = self.profile.brightness.target_max
            self.CONTRAST_MIN = self.profile.contrast.target_min
            self.CONTRAST_MAX = self.profile.contrast.target_max
            self.SATURATION_MIN = self.profile.saturation.target_min
            self.SATURATION_MAX = self.profile.saturation.target_max

    def _movie_source(self, video: str, tail: str) -> str:
        return movie_source(video, tail, self.max_analyze_seconds)

    def _frame_tags_command(self, video: str, tail: str, tags: str) -> list[str]:
        return frame_tags_command(self._movie_source(video, self._quality_input_filter(video, tail)), tags)

    def _input_limit_args(self) -> list[str]:
        limit = self.max_analyze_seconds
        if limit and limit > 0:
            return ["-t", f"{float(limit):.3f}"]
        return []

    _signalstats_cache: dict[tuple[Any, ...], dict[str, float]]

    def _signalstats_cache_key(self, video: str) -> tuple[Any, ...] | None:
        """Short-lived measurement identity, not a cryptographic integrity check."""
        try:
            source = Path(video).resolve()
            stat = source.stat()
        except (OSError, RuntimeError) as exc:
            logger.debug("Signalstats source identity unavailable: %s", type(exc).__name__)
            return None
        return (
            str(source),
            stat.st_dev,
            stat.st_ino,
            stat.st_size,
            stat.st_mtime_ns,
            stat.st_ctime_ns,
            self.max_analyze_seconds,
            self._SIGNALSTATS_ALL_TAGS,
            "limited_8bit_code_units_gray_full_v2",
        )

    def _get_all_signalstats(self, video: str) -> dict[str, float]:
        """Fetch all signalstats tags once per unchanged source and analysis window.

        Returns a dict mapping ``lavfi.signalstats.TAG`` to the mean across frames.
        On failure, returns an empty dict so callers fall back gracefully.
        """
        cache_key = self._signalstats_cache_key(video)
        if not hasattr(self, "_signalstats_cache"):
            self._signalstats_cache = {}
        elif cache_key is not None:
            means = self._signalstats_cache.pop(cache_key, None)
            if means is not None:
                self._signalstats_cache[cache_key] = means  # refresh LRU order
                return means

        try:
            cmd = self._frame_tags_command(video, "signalstats", self._SIGNALSTATS_ALL_TAGS)
            reduction = read_signalstats(cmd)
            means = reduction.means()
            if not means:
                logger.warning("ffprobe batch signalstats returned no usable frames")
                return {}
            if means and cache_key is not None and self._signalstats_cache_key(video) == cache_key:
                self._signalstats_cache[cache_key] = means
                while len(self._signalstats_cache) > QUALITY_SIGNALSTATS_CACHE_MAX_ENTRIES:
                    self._signalstats_cache.pop(next(iter(self._signalstats_cache)), None)
            return means
        except Exception as exc:
            logger.warning("ffprobe batch signalstats failed: %s", type(exc).__name__)
            return {}

    def _run_ffprobe(self, video: str, filter_name: str) -> dict[str, Any]:
        """Run ffprobe with signalstats filter and parse results."""
        try:
            cmd = self._frame_tags_command(video, "signalstats", filter_name)
            reduction = read_signalstats(cmd, retain_values=True)
            values = reduction.values.get(filter_name)
            if not values:
                return {"_error": _diagnostic("ffprobe_signalstats", "ffprobe returned no usable values")}
            return {"mean": reduction.means()[filter_name], "values": list(values)}
        except subprocess.TimeoutExpired:
            diagnostic = _diagnostic("ffprobe_signalstats", "ffprobe timed out", filter_name=filter_name)
            logger.warning("ffprobe signalstats timed out for %s (filter=%s)", video, filter_name)
            return {"_error": diagnostic}
        except Exception as exc:
            diagnostic = _diagnostic(
                "ffprobe_signalstats",
                "ffprobe signalstats failed",
                filter_name=filter_name,
                error_type=type(exc).__name__,
            )
            logger.warning(
                "ffprobe signalstats failed for %s (filter=%s): %s: %s", video, filter_name, type(exc).__name__, exc
            )
            return {"_error": diagnostic}

    def _run_ffmpeg_signalstats(self, video: str) -> dict[str, Any]:
        """Run ffmpeg with signalstats filter to get video statistics."""
        cmd = [
            _ffmpeg(),
            "-i",
            video,
            *self._input_limit_args(),
            "-vf",
            (
                "scale=out_range=tv,"
                f"format=pix_fmts={DEFAULT_QUALITY_SIGNALSTATS_FALLBACK_PIXEL_FORMATS},"
                "signalstats,metadata=mode=print"
            ),
            "-f",
            "null",
            "-",
        ]
        try:
            filter_index = cmd.index("-vf") + 1
            cmd[filter_index] = self._quality_input_filter(video, cmd[filter_index])
            reduction = read_ffmpeg_signalstats(cmd)
            return {tag.rsplit(".", 1)[-1].lower(): value for tag, value in reduction.means().items()}
        except subprocess.TimeoutExpired:
            logger.warning("ffmpeg signalstats timed out for %s", video)
            return {}
        except Exception as exc:
            logger.warning("ffmpeg signalstats failed for %s: %s: %s", video, type(exc).__name__, exc)
            return {}

    def _mean_signalstat(self, video: str, tag: str) -> float | None:
        """Return the mean for a signalstats frame tag, using the batch cache when available."""
        full_tag = f"lavfi.signalstats.{tag}"
        cached = self._get_all_signalstats(video)
        if full_tag in cached:
            return cached[full_tag]
        # Fallback: individual probe (handles edge cases where the batch failed)
        stats = self._run_ffprobe(video, full_tag)
        if not stats or "mean" not in stats:
            return None
        return float(stats["mean"])

    def _analyze_loudnorm(self, video: str) -> dict[str, Any]:
        """Analyze audio loudness using loudnorm filter."""
        cmd = [
            _ffmpeg(),
            "-i",
            video,
            *self._input_limit_args(),
            "-vn",
            "-af",
            "loudnorm=print_format=json",
            "-f",
            "null",
            "-",
        ]
        from .offline import offline_media_command

        cmd = offline_media_command(cmd)
        try:
            result = subprocess.run(  # noqa: S603
                cmd, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=QUALITY_GUARDRAILS_TIMEOUT
            )
            # Parse JSON from the output (it's embedded in stderr)
            stderr = result.stderr

            # Find the JSON portion
            json_start = stderr.find("{")
            json_end = stderr.rfind("}") + 1

            if json_start >= 0 and json_end > json_start:
                json_str = stderr[json_start:json_end]
                return json.loads(json_str)
            diagnostic = _diagnostic("ffmpeg_loudnorm", "ffmpeg loudnorm returned no JSON payload")
            logger.warning("ffmpeg loudnorm returned no JSON payload")
            return {"_error": diagnostic}
        except subprocess.TimeoutExpired:
            diagnostic = _diagnostic("ffmpeg_loudnorm", "ffmpeg loudnorm timed out")
            logger.warning("ffmpeg loudnorm timed out")
            return {"_error": diagnostic}
        except json.JSONDecodeError:
            diagnostic = _diagnostic("ffmpeg_loudnorm", "ffmpeg loudnorm returned invalid JSON")
            logger.warning("ffmpeg loudnorm returned invalid JSON")
            return {"_error": diagnostic}
        except Exception as exc:
            diagnostic = _diagnostic(
                "ffmpeg_loudnorm",
                "ffmpeg loudnorm failed",
                error_type=type(exc).__name__,
            )
            logger.warning("ffmpeg loudnorm failed: %s", type(exc).__name__)
            return {"_error": diagnostic}

    def _get_rgb_means(self, video: str) -> dict[str, Any] | None:
        """Get approximate mean RGB values for color balance analysis.

        Uses the batch signalstats cache (single ffprobe pass shared with
        brightness/contrast/saturation checks).
        """
        cached = self._get_all_signalstats(video)
        y_raw = cached.get("lavfi.signalstats.YAVG")
        u_raw = cached.get("lavfi.signalstats.UAVG")
        v_raw = cached.get("lavfi.signalstats.VAVG")
        if y_raw is None or u_raw is None or v_raw is None:
            diagnostic = _diagnostic("ffprobe_rgb_means", "batch signalstats returned incomplete YUV values")
            logger.warning("batch signalstats returned incomplete YUV values")
            return {"_error": diagnostic}
        # Signalstats reports 8-bit limited-range TV YUV (Y in [16, 235], U/V in [16, 240]).
        # Convert to full-range BT.601 RGB with the black-level offset (Y - 16) * 1.16438.
        y = max(0.0, (y_raw - 16.0) * (255.0 / 219.0))
        u = (u_raw - 128.0) * (255.0 / 224.0)
        v = (v_raw - 128.0) * (255.0 / 224.0)
        r = max(0.0, min(255.0, y + 1.402 * v))
        g = max(0.0, min(255.0, y - 0.344136 * u - 0.714136 * v))
        b = max(0.0, min(255.0, y + 1.772 * u))
        return {"r": r, "g": g, "b": b}

    @staticmethod
    def _finite_float_or_none(raw_val: Any, default: str) -> float | None:
        try:
            parsed = float(raw_val if raw_val is not None else default)
        except (TypeError, ValueError):
            return None
        return parsed if math.isfinite(parsed) else None

    def _evaluate_audio_loudness(self, input_i: float, input_tp: float | None) -> tuple[bool, float, str]:
        loudness_ok = self.AUDIO_LUFS_MIN <= input_i <= self.AUDIO_LUFS_MAX
        peak_ok = input_tp is None or input_tp <= self.AUDIO_TRUE_PEAK_MAX
        passed = loudness_ok and peak_ok

        deviation = abs(input_i - self.AUDIO_LUFS_TARGET)
        score = float(max(0, 100 - (deviation / 10) * 20))
        if input_tp is not None and input_tp > self.AUDIO_TRUE_PEAK_MAX:
            score = float(score * 0.5)  # Penalize clipping heavily

        messages = []
        if input_i < self.AUDIO_LUFS_MIN:
            messages.append(f"Audio is too quiet ({input_i:.1f} LUFS). Target: {self.AUDIO_LUFS_TARGET} LUFS")
        elif input_i > self.AUDIO_LUFS_MAX:
            messages.append(f"Audio is too loud ({input_i:.1f} LUFS). Target: {self.AUDIO_LUFS_TARGET} LUFS")
        else:
            messages.append(f"Audio loudness is good ({input_i:.1f} LUFS)")
        if input_tp is not None and input_tp > self.AUDIO_TRUE_PEAK_MAX:
            messages.append(f"Audio is clipping ({input_tp:.1f} dBTP). Reduce volume to prevent distortion.")
        return passed, score, " ".join(messages)

    def check_audio_levels(self, video: str) -> QualityReport:
        """Check audio isn't clipping or too quiet."""
        has_audio = self._has_audio_stream(video)
        if has_audio is False:
            # Fail closed: a silent master must not pass as a perfect score,
            # and audio/no-audio scores must stay comparable.
            return QualityReport(
                check_name="audio_levels",
                passed=False,
                score=0.0,
                message="No audio stream detected in video (audio stream required)",
                details={"has_audio": False, "reason": NO_AUDIO_STREAM_REASON},
            )

        loudness_data = self._analyze_loudnorm(video)
        if not loudness_data or loudness_data.get("_error"):
            details: dict[str, Any] = {"has_audio": has_audio}
            if loudness_data and loudness_data.get("_error"):
                details["diagnostic"] = loudness_data["_error"]
            return QualityReport(
                check_name="audio_levels",
                passed=False,
                score=0.0,
                message="Could not analyze audio levels (analysis failed)",
                details=details,
            )

        input_i = self._finite_float_or_none(loudness_data.get("input_i"), "-70")
        input_tp = self._finite_float_or_none(loudness_data.get("input_tp"), "-10")
        input_lra = self._finite_float_or_none(loudness_data.get("input_lra"), "1")
        if input_i is None:
            return QualityReport(
                check_name="audio_levels",
                passed=False,
                score=0.0,
                message=f"Audio is silent or unmeasurable (-inf LUFS). Target: {self.AUDIO_LUFS_TARGET} LUFS",
                details={
                    "lufs": None,
                    "true_peak": input_tp,
                    "loudness_range": input_lra,
                    "target_lufs": self.AUDIO_LUFS_TARGET,
                    "silent": True,
                },
            )

        passed, score, message = self._evaluate_audio_loudness(input_i, input_tp)
        return QualityReport(
            check_name="audio_levels",
            passed=passed,
            score=score,
            message=message,
            details={
                "lufs": input_i,
                "true_peak": input_tp,
                "loudness_range": input_lra,
                "target_lufs": self.AUDIO_LUFS_TARGET,
            },
        )

    def check_color_balance(self, video: str) -> QualityReport:
        """Check for color casts (RGB balance)."""
        rgb = self._get_rgb_means(video)

        if not rgb or "r" not in rgb:
            return QualityReport(
                check_name="color_balance",
                passed=False,
                score=0.0,
                message="Could not analyze color balance (analysis failed)",
                details={"diagnostic": rgb.get("_error")} if isinstance(rgb, dict) and rgb.get("_error") else {},
            )

        r, g, b = rgb["r"], rgb["g"], rgb["b"]

        # Calculate deviation from neutral gray (floor denominator so dark scenes
        # do not amplify modest shadow tints by dividing by near-zero mean luma).
        avg = (r + g + b) / 3
        denom = max(avg, 64.0)

        r_dev = abs(r - avg) / denom * 100
        g_dev = abs(g - avg) / denom * 100
        b_dev = abs(b - avg) / denom * 100

        max_deviation = max(r_dev, g_dev, b_dev)

        threshold = self.profile.color_balance_max_deviation
        passed = max_deviation < threshold

        score = float(max(0, 100 - max_deviation * 45 / threshold))

        # Determine color cast
        cast = []
        if r > avg * 1.1:
            cast.append("red")
        elif r < avg * 0.9:
            cast.append("cyan")

        if g > avg * 1.1:
            cast.append("green")
        elif g < avg * 0.9:
            cast.append("magenta")

        if b > avg * 1.1:
            cast.append("blue")
        elif b < avg * 0.9:
            cast.append("yellow")

        if cast and passed and threshold != QUALITY_PROFILES[DEFAULT_QUALITY_PROFILE].color_balance_max_deviation:
            message = f"Color cast within {self.profile.name} tolerance (max deviation: {max_deviation:.1f}%)"
        elif cast:
            cast_str = "/".join(cast)
            message = (
                f"Color cast detected: {cast_str} (max deviation: {max_deviation:.1f}%). "
                "Consider white balance correction."
            )
        else:
            message = f"Color balance is good (max deviation: {max_deviation:.1f}%)"

        return QualityReport(
            check_name="color_balance",
            passed=passed,
            score=score,
            message=message,
            details={
                "r_mean": r,
                "g_mean": g,
                "b_mean": b,
                "max_deviation": max_deviation,
                "max_allowed_deviation": threshold,
                "color_cast": cast if cast else None,
            },
        )

    def _measure_temporal_motion(self, video: str) -> dict[str, Any]:
        """Measure inter-frame temporal motion across the clip.

        FFmpeg ``tblend=all_mode=difference`` computes frame differences;
        ``signalstats`` measures their mean luma. Near-zero means little motion.
        Returns ``mean``, ``median``, ``static_fraction`` and ``frames``, or an
        ``_error`` diagnostic if analysis fails. Requires only FFmpeg.
        """
        try:
            cmd = self._frame_tags_command(video, DEFAULT_QUALITY_MOTION_FILTER, "lavfi.signalstats.YAVG")
            reduction = read_signalstats(cmd, retain_values=True, difference=True)
            values = reduction.values.get("lavfi.signalstats.YAVG", [])
            # tblend emits one fewer diff frame than source frames; a single
            # source frame yields no diff frames and cannot have "motion".
            if not values:
                diagnostic = _diagnostic("ffprobe_tblend_motion", "ffprobe returned no usable difference frames")
                logger.warning("ffprobe tblend motion returned no usable frames for %s", video)
                return {"_error": diagnostic}
            values = sorted(values)
            n = len(values)
            mean = reduction.means()["lavfi.signalstats.YAVG"]
            median = values[n // 2] if n % 2 else (values[n // 2 - 1] + values[n // 2]) / 2
            static = sum(1 for v in values if v < self.MOTION_STATIC_FRAME_FLOOR)
            return {
                "mean": mean,
                "median": median,
                "static_fraction": static / n,
                "frames": n,
            }
        except subprocess.TimeoutExpired:
            diagnostic = _diagnostic("ffprobe_tblend_motion", "ffprobe timed out")
            logger.warning("ffprobe tblend motion timed out for %s", video)
            return {"_error": diagnostic}
        except Exception as exc:
            diagnostic = _diagnostic(
                "ffprobe_tblend_motion", "ffprobe tblend motion failed", error_type=type(exc).__name__
            )
            logger.warning("ffprobe tblend motion failed for %s: %s: %s", video, type(exc).__name__, exc)
            return {"_error": diagnostic}

    def check_motion(self, video: str) -> QualityReport:
        """Check the clip has enough temporal motion (not a frozen slideshow).

        Image-to-video and social creative are expected to actually move. A clip
        that is technically clean but visually frozen (a slideshow / Ken Burns
        sequence with insufficient motion) is flagged here as an advisory
        recommendation rather than a hard technical failure, matching issue #10.
        """
        stats = self._measure_temporal_motion(video)

        if not stats or stats.get("_error") or "static_fraction" not in stats:
            # Analysis failed: report as not-passed so the diagnostic surfaces,
            # consistent with the other checks' failure semantics.
            return QualityReport(
                check_name="temporal_motion",
                passed=False,
                score=0.0,
                message="Could not analyze temporal motion (analysis failed)",
                details={"diagnostic": stats.get("_error")} if isinstance(stats, dict) else {},
            )

        static_fraction = stats["static_fraction"]
        is_slideshow = static_fraction >= self.MOTION_STATIC_FRACTION_MAX

        # Score scales inversely with how static the clip is: a fully static
        # clip scores 0, a continuously-moving clip scores 100.
        score = float(max(0.0, min(100.0, (1.0 - static_fraction) * 100.0)))

        if is_slideshow:
            message = (
                f"Low temporal motion detected ({static_fraction * 100:.0f}% of frames are near-static). "
                "Verify this isn't an unintended slideshow — image-to-video output should actually move."
            )
        else:
            message = f"Temporal motion is adequate ({static_fraction * 100:.0f}% near-static frames)"

        return QualityReport(
            check_name="temporal_motion",
            passed=not is_slideshow,
            score=score,
            message=message,
            details={
                "static_fraction": static_fraction,
                "mean_motion": stats["mean"],
                "median_motion": stats["median"],
                "frames_analyzed": stats["frames"],
                "static_frame_floor": self.MOTION_STATIC_FRAME_FLOOR,
                "static_fraction_threshold": self.MOTION_STATIC_FRACTION_MAX,
            },
        )

    def check_padding_letterbox(self, video: str) -> QualityReport:
        """Detect black letterbox/pillarbox bands and non-native vertical geometry via cropdetect."""
        try:
            from .engine_probe import probe as _probe
            import re

            info = _probe(video)
            w, h = int(getattr(info, "width", 0) or 0), int(getattr(info, "height", 0) or 0)
            if w <= 0 or h <= 0:
                return QualityReport(
                    check_name="padding_letterbox",
                    passed=True,
                    score=100.0,
                    message="Geometry unavailable for padding check",
                    details={},
                )
            cmd = [
                _ffmpeg(),
                "-v",
                "info",
                *self._input_limit_args(),
                "-i",
                video,
                "-vf",
                "cropdetect=24:2:0",
                "-frames:v",
                "12",
                "-f",
                "null",
                "-",
            ]
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=30)  # noqa: S603
            matches = re.findall(r"crop=(\d+):(\d+):(\d+):(\d+)", (proc.stderr or "") + (proc.stdout or ""))
            if not matches:
                return QualityReport(
                    check_name="padding_letterbox",
                    passed=True,
                    score=100.0,
                    message="No padding/letterbox bands detected",
                    details={"width": w, "height": h},
                )
            best = max(matches, key=lambda m: int(m[0]) * int(m[1]))
            cw, ch, cx, cy = int(best[0]), int(best[1]), int(best[2]), int(best[3])
            area_ratio = (cw * ch) / float(w * h)
            pad_left, pad_right = cx, w - (cx + cw)
            pad_top, pad_bottom = cy, h - (cy + ch)
            symmetric_letterbox = (
                pad_top >= 16 and pad_bottom >= 16 and abs(pad_top - pad_bottom) <= max(24, int(h * 0.1))
            )
            symmetric_pillarbox = (
                pad_left >= 16 and pad_right >= 16 and abs(pad_left - pad_right) <= max(24, int(w * 0.1))
            )
            if cw > 0 and ch > 0 and area_ratio < 0.72 and (symmetric_letterbox or symmetric_pillarbox):
                pct = round(area_ratio * 100.0, 1)
                non_native = (h > w) and (cw >= ch)
                geom_note = " (non-native vertical geometry)" if non_native else ""
                return QualityReport(
                    check_name="padding_letterbox",
                    passed=False,
                    score=0.0,
                    message=(
                        f"padding/letterbox bands detected{geom_note}: "
                        f"active content is {cw}x{ch} inside {w}x{h} ({pct}% of frame)"
                    ),
                    details={
                        "reason": "padding/letterbox",
                        "frame": f"{w}x{h}",
                        "content": f"{cw}x{ch}",
                        "content_area_pct": pct,
                        "non_native_vertical": non_native,
                    },
                )
            return QualityReport(
                check_name="padding_letterbox",
                passed=True,
                score=100.0,
                message=f"Full-frame geometry ({cw}x{ch} of {w}x{h})",
                details={
                    "frame": f"{w}x{h}",
                    "content": f"{cw}x{ch}",
                    "content_area_pct": round(area_ratio * 100.0, 1),
                },
            )
        except Exception as exc:
            return QualityReport(
                check_name="padding_letterbox",
                passed=True,
                score=100.0,
                message=f"Padding check skipped: {exc}",
                details={},
            )

    def run_all_checks(self, video: str) -> list[QualityReport]:
        """Run all quality checks and return reports."""
        checks = [
            self.check_brightness(video),
            self.check_contrast(video),
            self.check_saturation(video),
            self.check_audio_levels(video),
            self.check_color_balance(video),
            self.check_motion(video),
            self.check_padding_letterbox(video),
        ]
        return checks

    # Warn about slideshows without hard-failing a deliberately calm shot.
    ADVISORY_CHECKS = ("temporal_motion",)

    def generate_report(self, video: str) -> dict[str, Any]:
        """Generate comprehensive quality report."""
        checks = self.run_all_checks(video)

        gating = [c for c in checks if c.check_name not in self.ADVISORY_CHECKS]
        overall_score = sum(c.score for c in gating) / len(gating) if gating else 0.0
        all_passed = all(c.passed for c in gating)

        report: dict[str, Any] = {
            "video": video,
            "analysis_domain": {
                "signal_units": "8bit_limited_range_code_values",
                "input_range": "frame_metadata_or_yuvj; otherwise_limited_assumed",
                "grayscale_input": "full_range_even_if_tv_tagged",
                "transfer_conversion": "none",
                "applicability": "SDR_code_value_heuristics; HDR_delivery_acceptance_not_evaluated",
            },
            "overall_score": round(overall_score, 1),
            "all_passed": all_passed,
            "profile": self.profile.receipt(),
            "checks": [
                {
                    "name": c.check_name,
                    "passed": c.passed,
                    "score": round(c.score, 1),
                    "message": c.message,
                    "details": c.details,
                }
                for c in checks
            ],
            "recommendations": [c.message for c in checks if not c.passed],
        }
        if self.profile.name != DEFAULT_QUALITY_PROFILE:
            report["profile_baseline"] = self._default_profile_baseline(video, gating)
        return report

    def _default_profile_baseline(self, video: str, gating: list[QualityReport]) -> dict[str, Any]:
        """Score the same measurements under the camera-footage profile.

        A profile switch can turn a failing score into a passing one. Putting
        the default score beside it makes that visible to whoever reads the
        report. The picture checks reuse this run's signalstats, so no second
        decode happens.
        """
        baseline = VisualQualityGuardrails(max_analyze_seconds=self.max_analyze_seconds)
        baseline._signalstats_cache = getattr(self, "_signalstats_cache", {})
        visual = {
            c.check_name: c
            for c in (
                baseline.check_brightness(video),
                baseline.check_contrast(video),
                baseline.check_saturation(video),
            )
        }
        if self.profile.color_balance_max_deviation != baseline.profile.color_balance_max_deviation:
            visual["color_balance"] = baseline.check_color_balance(video)
        rescored = [visual.get(c.check_name, c) for c in gating]
        score = sum(c.score for c in rescored) / len(rescored) if rescored else 0.0
        return {
            "profile": DEFAULT_QUALITY_PROFILE,
            "overall_score": round(score, 1),
            "failed_checks": [c.check_name for c in rescored if not c.passed],
        }


def quality_check(
    video: str,
    fail_on_warning: bool = False,
    max_analyze_seconds: float | None = None,
    profile: str | None = None,
) -> dict[str, Any]:
    """Public API for quality checking a video.

    Args:
        video: Path to video file
        fail_on_warning: If True, treat warnings as failures
        profile: Picture-heuristics profile (``default``, ``dark-grade``,
            ``ui-capture-dark``, ``ui-capture-light``); recorded in the report.

    Returns:
        Quality report dictionary
    """
    resolve_quality_profile(profile)
    video = _validate_input_path(video)
    guardrails = VisualQualityGuardrails(max_analyze_seconds=max_analyze_seconds, profile=profile)
    report = guardrails.generate_report(video)

    if fail_on_warning:
        # The stricter score threshold must never erase a failed check.
        report["all_passed"] = bool(report["all_passed"]) and report["overall_score"] >= 80

    return report


def _report_missing_audio_stream(report: dict[str, Any]) -> bool:
    """Whether a quality report's audio_levels check failed for having no audio stream."""
    for check in report.get("checks", []):
        if check.get("name") != "audio_levels":
            continue
        details = check.get("details") or {}
        return details.get("reason") == NO_AUDIO_STREAM_REASON and check.get("passed") is not True
    return False


def _profile_gate_failures(report: dict[str, Any]) -> list[str]:
    """Visual checks that fail a profile which makes its bands hard limits."""
    profile = report.get("profile") or {}
    if not profile.get("visual_checks_gate"):
        return []
    gated = (*VISUAL_PROFILE_CHECKS, "color_balance") if profile.get("name") == "dark-grade" else VISUAL_PROFILE_CHECKS
    return [c["name"] for c in report.get("checks", []) if c.get("name") in gated and c.get("passed") is not True]


def assert_quality(
    video: str,
    min_score: float = DEFAULT_QUALITY_GATE_SCORE,
    max_analyze_seconds: float | None = None,
    require_audio: bool = True,
    profile: str | None = None,
    profile_reason: str | None = None,
) -> dict[str, Any]:
    """Hard quality gate for agent workflows before publishing output.

    A video with no audio stream fails this gate even when its overall score
    meets ``min_score``; pass ``require_audio=False`` to opt out explicitly.
    Under a non-default ``profile`` the relaxed picture bands are hard limits:
    any failed brightness/contrast/saturation check fails the gate.

    If the cut fails under the default profile, a non-default profile passes only
    with a ``profile_reason`` ("screen recording of a dark editor"), recorded with
    both scores in ``profile_override``.
    """
    report = quality_check(video, fail_on_warning=False, max_analyze_seconds=max_analyze_seconds, profile=profile)
    audio_missing = require_audio and _report_missing_audio_stream(report)
    score_ok = report["overall_score"] >= min_score
    profile_failures = _profile_gate_failures(report)
    baseline, reason = report.get("profile_baseline"), (profile_reason or "").strip()[:200]
    default_would_fail = bool(baseline) and float(baseline["overall_score"]) < min_score
    unexplained_switch = default_would_fail and not reason
    if baseline and reason:
        report["profile_override"] = {
            "reason": reason,
            "profile": report["profile"]["name"],
            "profile_score": report["overall_score"],
            "default_score": baseline["overall_score"],
            "default_failed_checks": baseline["failed_checks"],
        }
    # ``all_passed`` stays the per-check aggregate from ``quality_check``; the
    # score gate gets its own fields so a passing gate never reads as
    # "every check passed" over failed checks.
    advisory = VisualQualityGuardrails.ADVISORY_CHECKS
    padding_failed = any(
        c.get("name") == "padding_letterbox" and c.get("passed") is not True for c in report.get("checks", [])
    )
    report["gate_passed"] = (
        score_ok and not audio_missing and not padding_failed and not profile_failures and not unexplained_switch
    )
    report["min_score"] = min_score
    report["failed_checks"] = [
        c["name"] for c in report.get("checks", []) if not c.get("passed") and c.get("name") not in advisory
    ]
    if not report["gate_passed"]:
        failures: list[str] = []
        overall_score = float(report["overall_score"])
        if not score_ok:
            failures.append(f"score {overall_score:.1f} < {min_score:.1f}")
        if audio_missing:
            failures.append("no audio stream detected (audio required)")
        if padding_failed:
            pad_msgs = [
                c.get("message") or "padding/letterbox detected"
                for c in report.get("checks", [])
                if c.get("name") == "padding_letterbox" and c.get("passed") is not True
            ]
            failures.extend(pad_msgs)
        if profile_failures:
            failures.append(f"{report['profile']['name']} profile limits failed: {', '.join(profile_failures)}")
        for chk in report.get("checks", []):
            name = chk.get("name")
            if chk.get("passed") is not True and name not in advisory and name != "padding_letterbox":
                msg = (chk.get("message") or "").strip()
                if msg and msg not in failures:
                    failures.append(f"{name}: {msg}")
        if unexplained_switch:
            failures.append(
                f"{report['profile']['name']} scores {overall_score:.1f} but the default profile scores "
                f"{float(baseline['overall_score']):.1f}; pass profile_reason to say why this profile fits the cut"
            )
        recommendations = "; ".join(report.get("recommendations", []))
        raise MCPVideoError(
            f"Quality gate failed: {'; '.join(failures)}. {recommendations}",
            error_type="quality_error",
            code="quality_gate_failed",
            suggested_action={
                "auto_fix": False,
                "description": "Inspect storyboard/thumbnail, fix visual/audio issues, then rerun quality checks.",
            },
        )
    return report
