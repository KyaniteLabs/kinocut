"""Hard black-leader detection and the analysis window that skips it.

A clip may open on a hard black leader (a slate, a fade-up from black, an
encoder pad). The leader is not picture the author chose, so every picture
measurement — framing geometry, brightness, contrast, saturation, motion —
must start at the first non-black frame instead of at t=0. Otherwise a black
leader drags the whole analysis down and the gate rejects a clip whose actual
content is fine.

Detection is bounded: the leader may only be looked for within
``BLACK_LEAD_LOOKAHEAD_SECONDS`` of the start, and a source that is still
black there fails closed rather than reporting a picture that is not there.
"""

from __future__ import annotations

import logging
import re
import subprocess
from pathlib import Path
from typing import Any

from .engine_probe import probe
from .engine_runtime_utils import _ffmpeg
from .limits import QUALITY_GUARDRAILS_TIMEOUT
from .offline import offline_media_command

logger = logging.getLogger(__name__)

#: How far past the first frame the gate may look for the first picture frame.
BLACK_LEAD_LOOKAHEAD_SECONDS = 10.0

_BLACKDETECT_RE = re.compile(
    r"black_start:(-?\d+(?:\.\d+)?)\s+black_end:(-?\d+(?:\.\d+)?)\s+black_duration:(-?\d+(?:\.\d+)?)"
)


def find_black_lead(video: str, *, max_analyze_seconds: float | None = None) -> tuple[float | None, str]:
    """Find where a hard black opening ends.

    Returns ``(offset, note)``. ``offset`` is the time from the first frame to
    the first non-black frame. It is ``None`` when there is none within the
    look-ahead or the scan itself fails; ``note`` says which. Every failure is a
    ``None``, so the caller keeps its fail-closed result.
    """
    bound = BLACK_LEAD_LOOKAHEAD_SECONDS
    if max_analyze_seconds and max_analyze_seconds > 0:
        bound = min(bound, float(max_analyze_seconds))
    try:
        info = probe(video)
        duration = float(getattr(info, "duration", 0.0) or 0.0)
        fps = float(getattr(info, "fps", 0.0) or 0.0)
    except Exception as exc:
        logger.warning("Black-lead probe failed: %s", type(exc).__name__)
        return None, f"black-lead probe failed ({type(exc).__name__})"
    slack = 0.5 / fps if fps > 0 else 0.0
    cmd = offline_media_command(
        [
            _ffmpeg(),
            "-v",
            "info",
            "-i",
            video,
            "-t",
            f"{bound:.3f}",
            "-vf",
            "setpts=PTS-STARTPTS,blackdetect=d=0",
            "-f",
            "null",
            "-",
        ]
    )
    try:
        proc = subprocess.run(  # noqa: S603
            cmd,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=QUALITY_GUARDRAILS_TIMEOUT,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return None, "black-lead scan timed out"
    if proc.returncode != 0:
        return None, f"black-lead scan failed (ffmpeg exit {proc.returncode})"
    match = _BLACKDETECT_RE.search(proc.stderr or "")
    if not match:
        return None, "black-lead scan reported no black segment"
    start, end = float(match.group(1)), float(match.group(2))
    if start > slack:
        return None, "opening frame is not black"
    reach = min(bound, duration) if duration > 0 else bound
    if end >= reach - 2 * slack - 1e-6:
        scope = (
            f"throughout its {duration:.1f} s"
            if duration > 0 and duration <= bound
            else f"for at least the first {bound:.1f} s (look-ahead limit)"
        )
        return None, f"no picture {scope}: source is black"
    return max(0.0, end - slack), f"{end:.3f} s black leader before the first picture frame"


class BlackLeadWindow:
    """Cache one black-lead detection per source so one analysis scans once."""

    def __init__(self) -> None:
        self._cache: dict[tuple[Any, ...], tuple[float | None, str]] = {}

    def detect(self, video: str, *, max_analyze_seconds: float | None = None) -> tuple[float | None, str]:
        """Return the cached ``(offset, note)`` for this source."""
        key = self._key(video, max_analyze_seconds)
        if key is not None and key in self._cache:
            return self._cache[key]
        result = find_black_lead(video, max_analyze_seconds=max_analyze_seconds)
        if key is not None:
            self._cache[key] = result
        return result

    def offset(self, video: str, *, max_analyze_seconds: float | None = None) -> float:
        """Seconds to skip before the first picture frame; 0.0 when there is none."""
        lead, _note = self.detect(video, max_analyze_seconds=max_analyze_seconds)
        return lead or 0.0

    def _key(self, video: str, max_analyze_seconds: float | None) -> tuple[Any, ...] | None:
        """Short-lived measurement identity, not a cryptographic integrity check."""
        try:
            source = Path(video).resolve()
            stat = source.stat()
        except (OSError, RuntimeError):
            return None
        return (
            str(source),
            stat.st_dev,
            stat.st_ino,
            stat.st_size,
            stat.st_mtime_ns,
            stat.st_ctime_ns,
            max_analyze_seconds,
        )
