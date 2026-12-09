"""Focused visual checks composed into :mod:`kinocut.quality_guardrails`."""

from __future__ import annotations

from .quality_framing import measure_framing
from .quality_guardrail_types import QualityReport, _diagnostic, _metric
from .quality_profiles import DEFAULT_QUALITY_PROFILE


class QualityChecksMixin:
    """Brightness, contrast and saturation checks for the visual guardrail engine."""

    def check_brightness(self, video: str) -> QualityReport:
        """Check video brightness is in acceptable range."""
        cached = self._get_all_signalstats(video)
        y_avg = cached.get("lavfi.signalstats.YAVG")

        if y_avg is None:
            stats = self._run_ffprobe(video, "lavfi.signalstats.YAVG")
            if not stats or "mean" not in stats:
                stats = self._run_ffmpeg_signalstats(video)
                if not stats or "yavg" not in stats:
                    return QualityReport(
                        check_name="brightness",
                        passed=False,
                        score=0.0,
                        message="Could not analyze brightness (no video stream or analysis failed)",
                        details={"diagnostic": stats.get("_error")} if stats else {},
                    )
                y_avg = stats["yavg"]
            else:
                y_avg = stats["mean"]

        passed = self.BRIGHTNESS_TARGET_MIN <= y_avg <= self.BRIGHTNESS_TARGET_MAX
        score = self.profile.brightness.score(y_avg)

        if y_avg < self.BRIGHTNESS_MIN:
            message = f"Video has crushed blacks (brightness: {y_avg:.1f}). Consider lifting shadows."
        elif y_avg > self.BRIGHTNESS_MAX:
            message = f"Video has blown highlights (brightness: {y_avg:.1f}). Consider lowering exposure."
        elif y_avg < self.BRIGHTNESS_TARGET_MIN:
            message = f"Video is quite dark (brightness: {y_avg:.1f}). Consider slight brightness increase."
        elif y_avg > self.BRIGHTNESS_TARGET_MAX:
            message = f"Video is quite bright (brightness: {y_avg:.1f}). Consider slight brightness decrease."
        else:
            message = f"Brightness is well-balanced (brightness: {y_avg:.1f})"

        return QualityReport(
            check_name="brightness",
            passed=passed,
            score=score,
            message=message,
            details={"y_avg": y_avg, "target_range": [self.BRIGHTNESS_TARGET_MIN, self.BRIGHTNESS_TARGET_MAX]},
        )

    def check_contrast(self, video: str) -> QualityReport:
        """Check video has adequate contrast."""
        metric_name = "ffmpeg.signalstats.YHIGH-YLOW"
        y_high = self._mean_signalstat(video, "YHIGH")
        y_low = self._mean_signalstat(video, "YLOW")
        if y_high is None or y_low is None:
            metric_name = "ffmpeg.signalstats.YMAX-YMIN"
            y_high = self._mean_signalstat(video, "YMAX")
            y_low = self._mean_signalstat(video, "YMIN")
        if y_high is None or y_low is None:
            metric = _metric(metric_name, None, "percent_of_8bit_luma_range")
            return QualityReport(
                check_name="contrast",
                passed=False,
                score=0.0,
                message="Could not analyze contrast (analysis failed)",
                details={
                    "diagnostic": _diagnostic("ffprobe_signalstats", "missing luminance range values"),
                    "metric": metric,
                },
            )

        luma_spread = max(0.0, (y_high - y_low) / 2.56)
        metric = _metric(
            metric_name,
            luma_spread,
            "percent_of_8bit_luma_range",
            raw={"y_low": y_low, "y_high": y_high, "unit": "8bit_luma"},
        )
        passed = self.CONTRAST_MIN <= luma_spread <= self.CONTRAST_MAX
        score = self.profile.contrast.score(luma_spread)

        if luma_spread < self.CONTRAST_MIN:
            message = (
                f"Video has low contrast (luma spread: {luma_spread:.1f}%). "
                "Image may appear flat. Consider increasing contrast."
            )
        elif luma_spread > self.CONTRAST_MAX:
            message = f"Video has very high contrast (luma spread: {luma_spread:.1f}%). May lose detail in shadows/highlights."
        else:
            message = f"Contrast is good (luma spread: {luma_spread:.1f}%)"

        return QualityReport(
            check_name="contrast",
            passed=passed,
            score=score,
            message=message,
            details={
                "y_std": luma_spread,
                "y_low": y_low,
                "y_high": y_high,
                "target_range": [self.CONTRAST_MIN, self.CONTRAST_MAX],
                "metric": metric,
            },
        )

    def check_saturation(self, video: str) -> QualityReport:
        """Check saturation levels."""
        sat_avg = self._mean_signalstat(video, "SATAVG")
        if sat_avg is None:
            metric = _metric(
                "ffmpeg.signalstats.SATAVG",
                None,
                "percent_of_8bit_yuv_saturation_range",
                raw={"value": None, "unit": "signalstats_chroma_magnitude", "full_scale": 181.0},
            )
            return QualityReport(
                check_name="saturation",
                passed=False,
                score=0.0,
                message="Could not analyze saturation (analysis failed)",
                details={
                    "diagnostic": _diagnostic("ffprobe_signalstats", "missing SATAVG values"),
                    "metric": metric,
                },
            )

        # signalstats SATAVG is a per-pixel saturation average. 181 is a
        # practical full-saturation ceiling for 8-bit YUV in FFmpeg output.
        saturation_pct = (sat_avg / 181) * 100
        metric = _metric(
            "ffmpeg.signalstats.SATAVG",
            saturation_pct,
            "percent_of_8bit_yuv_saturation_range",
            raw={"value": sat_avg, "unit": "signalstats_chroma_magnitude", "full_scale": 181.0},
        )

        passed = self.SATURATION_MIN <= saturation_pct <= self.SATURATION_MAX

        score = self.profile.saturation.score(saturation_pct)
        y_avg = (
            self._mean_signalstat(video, "YAVG")
            if self.profile.name == DEFAULT_QUALITY_PROFILE and saturation_pct < self.SATURATION_MIN
            else None
        )
        sat_max = self._mean_signalstat(video, "SATMAX") if y_avg is not None and y_avg < 90.0 else None
        brand_dark_chroma = sat_max is not None and sat_max >= 25.0

        details: dict[str, object] = {"saturation_pct": saturation_pct, "sat_avg": sat_avg, "metric": metric}
        if sat_max is not None:
            details["sat_max"] = sat_max

        if brand_dark_chroma:
            passed = True
            score = max(score, 85.0)
            details["brand_dark_accent_chroma"] = True
            message = (
                f"Brand-dark palette with accent chroma (mean saturation: {saturation_pct:.1f}%, peak: {sat_max:.1f})"
            )
        elif saturation_pct < self.SATURATION_MIN:
            message = f"Video appears desaturated (estimated: {saturation_pct:.1f}%). Consider increasing saturation."
        elif saturation_pct > self.SATURATION_MAX:
            message = f"Video appears oversaturated (estimated: {saturation_pct:.1f}%). Consider reducing saturation."
        else:
            message = f"Saturation is well-balanced (estimated: {saturation_pct:.1f}%)"

        return QualityReport(
            check_name="saturation",
            passed=passed,
            score=score,
            message=message,
            details=details,
        )

    def _measure_framing(self, video: str) -> dict[str, object]:
        try:
            return measure_framing(
                video,
                max_analyze_seconds=getattr(self, "max_analyze_seconds", None),
                lead=self._detect_black_lead(video),
            )
        except Exception as exc:
            return {
                "_error": _diagnostic("ffmpeg_cropdetect", "framing analysis failed", error_type=type(exc).__name__)
            }

    def check_framing(self, video: str) -> QualityReport:
        """Check for letterbox/pillarbox padding and non-native vertical geometry."""
        stats = self._measure_framing(video)
        if not isinstance(stats, dict) or not stats or stats.get("_error"):
            diagnostic = (
                stats.get("_error")
                if isinstance(stats, dict) and stats.get("_error")
                else _diagnostic("ffmpeg_cropdetect", "framing geometry unavailable")
            )
            return QualityReport(
                check_name="framing",
                passed=False,
                score=0.0,
                message="Framing geometry unavailable (analysis failed)",
                details={"diagnostic": diagnostic},
            )

        try:
            fw, fh = int(stats["frame_width"]), int(stats["frame_height"])
            aw, ah = int(stats["active_width"]), int(stats["active_height"])
            active_pct = float(stats["active_area_fraction"]) * 100.0
            lb_pct = float(stats["letterbox_fraction"]) * 100.0
            pb_pct = float(stats["pillarbox_fraction"]) * 100.0
        except (KeyError, TypeError, ValueError) as exc:
            return QualityReport(
                check_name="framing",
                passed=False,
                score=0.0,
                message="Framing geometry unavailable (invalid metrics)",
                details={
                    "diagnostic": _diagnostic(
                        "ffmpeg_cropdetect", "invalid framing metrics", error_type=type(exc).__name__
                    )
                },
            )

        if stats.get("all_black"):
            passed = False
            score = 0.0
            message = f"Framing geometry unavailable (all-black or negligible active picture {aw}x{ah} in {fw}x{fh})"
        elif stats.get("is_padded_vertical"):
            passed = False
            score = round(max(0.0, active_pct), 1)
            message = (
                f"Padded widescreen in a vertical frame (padding/letterbox: {lb_pct:.1f}% black bars, "
                f"active picture {aw}x{ah} = {active_pct:.1f}% of {fw}x{fh} frame; non-native vertical geometry)"
            )
        elif stats.get("is_letterboxed"):
            passed = False
            score = round(max(0.0, active_pct), 1)
            message = (
                f"Letterbox padding detected ({lb_pct:.1f}% black bars, "
                f"active picture {aw}x{ah} = {active_pct:.1f}% of {fw}x{fh} frame)"
            )
        elif stats.get("is_pillarboxed"):
            passed = False
            score = round(max(0.0, active_pct), 1)
            message = (
                f"Pillarbox padding detected ({pb_pct:.1f}% black bars, "
                f"active picture {aw}x{ah} = {active_pct:.1f}% of {fw}x{fh} frame)"
            )
        else:
            passed = True
            score = 100.0
            message = f"Framing is full-frame ({aw}x{ah} active in {fw}x{fh})"

        return QualityReport(check_name="framing", passed=passed, score=score, message=message, details=dict(stats))
