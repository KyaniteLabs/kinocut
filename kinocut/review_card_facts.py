"""What a Video Receipt shows beside the player and what it measured: stills, loudness, review actions.

Kept apart from :mod:`kinocut.review_card`, which builds and writes the card itself.
"""

from __future__ import annotations

import math
import re
from typing import Any

from .defaults import DEFAULT_AUDIO_NORMALIZE_TRUE_PEAK_DBTP, DEFAULT_LUFS_TARGET

# Shots beside the player: four stills from the cut, each small enough that the four stay far below the sheet budget.
_SHOT_COUNT = 4
_SHOT_WIDTH = 240
_SHOT_MAX_BYTES = 14 * 1024
# Loudness is one pass over the whole track; past this length the card leaves the fact out rather than stall.
_AUDIO_FACT_MAX_DURATION = 15 * 60.0
# True peaks under this cannot be heard over normal playback. Digital silence itself measures
# -inf dBTP, which parses but is not finite and lands on the loudness-only verdict instead.
_SILENT_TRUE_PEAK_DBTP = -59.0

_LOUDNORM_INTEGRATED = re.compile(r'"input_i"\s*:\s*"(-?(?:\d+(?:\.\d+)?|inf))"')
_LOUDNORM_TRUE_PEAK = re.compile(r'"input_tp"\s*:\s*"(-?(?:\d+(?:\.\d+)?|inf))"')
# FFmpeg's wording for this refusal varies by build: some name the stream, some print the map empty.
_NO_AUDIO_STREAM = re.compile(r"Stream map .*matches no streams")


def _shot_bytes(frames: list[str], duration: float) -> list[tuple[str, bytes, str]]:
    """Up to four small stills spread across the cut, each labelled with where it sits in the cut.

    The stills are the card's own sampled frames, cut down in process, so the card launches no extra
    FFmpeg run. Without Pillow a frame goes in as it is, and one too large to carry is left out.
    """
    if not frames:
        return []
    # Frame k sits at (k + 1) intervals in, the same spacing the card sampled them at.
    timestamps = [duration * (k + 1) / (len(frames) + 1) for k in range(len(frames))]
    wanted = min(_SHOT_COUNT, len(frames))
    picks = sorted({round(i * (len(frames) - 1) / (wanted - 1)) for i in range(wanted)} if wanted > 1 else {0})
    shots: list[tuple[str, bytes, str]] = []
    for number, index in enumerate(picks, 1):
        with open(frames[index], "rb") as handle:
            data = _shrunk_jpeg(handle.read())
        if len(data) > _SHOT_MAX_BYTES:
            continue
        moment = timestamps[index]
        label = f"Shot {number} of {len(picks)} at {int(moment // 60):02d}:{int(moment % 60):02d}"
        shots.append((label, data, "image/jpeg"))
    return shots


def _shrunk_jpeg(data: bytes) -> bytes:
    """A still no wider than ``_SHOT_WIDTH``, re-encoded small; the input itself when that cannot be done."""
    try:
        from io import BytesIO

        from PIL import Image  # type: ignore[import-untyped]

        with Image.open(BytesIO(data)) as source:
            still = source.copy()
        still.thumbnail((_SHOT_WIDTH, _SHOT_WIDTH))
        sink = BytesIO()
        still.save(sink, "JPEG", quality=76, optimize=True)
        shrunk = sink.getvalue()
    except Exception:  # no Pillow, or a frame it cannot read: the frame is still a usable still
        return data
    return shrunk if len(shrunk) < len(data) else data


def _true_peak(log: str) -> float:
    """The pass's true peak in dBTP, or ``nan`` when it printed no readable one."""
    found = _LOUDNORM_TRUE_PEAK.search(log)
    if found is None:
        return math.nan
    try:
        return float(found[1])
    except ValueError:
        return math.nan


def _audio_fact(input_path: str, info: Any) -> str | None:
    """Integrated loudness and true peak of the cut, from the one pass the card spends on its audio.

    ``None`` means not measured (a cut too long to scan, or a track FFmpeg could not read here).
    ``none`` and ``silent`` describe what the file holds. ``silent`` is decided from the true
    peak's energy, never from the gated loudness alone: loudnorm prints no integrated reading
    for a clip too short to gate one (a 200 ms tone measures input_i=-inf at -18 dBTP), and
    such a clip is described as too short, not as silent.
    """
    from .errors import ProcessingError
    from .ffmpeg_helpers import _run_ffmpeg

    if not 0 < info.duration <= _AUDIO_FACT_MAX_DURATION:
        return None
    try:
        log = _run_ffmpeg(
            [
                "-nostdin",
                "-hide_banner",
                "-nostats",
                "-i",
                input_path,
                "-map",
                "0:a:0",
                "-vn",
                "-sn",
                "-dn",
                "-af",
                "loudnorm=print_format=json",
                "-f",
                "null",
                "-",
            ]
        ).stderr
    except ProcessingError as exc:
        # Asking for the first audio stream is refused before anything is decoded when there is none.
        return "none" if _NO_AUDIO_STREAM.search(exc.full_stderr or "") else None
    except Exception:  # a fact the card cannot measure is left out; it never stops the card
        return None
    integrated = _LOUDNORM_INTEGRATED.search(log)
    if integrated is None:
        return None
    try:
        lufs = float(integrated[1])
    except ValueError:
        lufs = math.nan
    peak = _true_peak(log)
    if math.isfinite(peak):
        # Peak energy decides silence: a track the meter could not gate is still audible.
        if peak < _SILENT_TRUE_PEAK_DBTP:
            return "silent"
        if not math.isfinite(lufs):
            return f"too short to measure loudness · {peak:.1f} dBTP".replace("-", "\u2212")
        return f"{lufs:.1f} LUFS · {peak:.1f} dBTP".replace("-", "\u2212")
    # No readable true peak (an FFmpeg without it, or true digital silence): decide from the
    # loudness alone, as the card always did.
    if not math.isfinite(lufs) or lufs < -70.0:
        return "silent"
    return f"{lufs:.1f} LUFS".replace("-", "\u2212")


def _fit(limit: int, *candidates: str) -> str | None:
    """The first prompt that fits what a card button may send, or ``None``."""
    return next((candidate for candidate in candidates if len(candidate) <= limit), None)


def _review_actions(input_path: str, name: str, input_sha256: str, limit: int) -> list[tuple[str, str]]:
    """Recheck audio and Adjust grade, each with a prompt of at most ``limit`` characters.

    A prompt is left out when no shortening of the path makes it fit; the card keeps the rest of its actions.
    """
    # The delivery target is the one audio normalization applies by default.
    recheck_ask = (
        "measure integrated loudness in LUFS and true peak in dBTP, report both, and normalize to "
        f"{DEFAULT_LUFS_TARGET:g} LUFS with true peak at or under {DEFAULT_AUDIO_NORMALIZE_TRUE_PEAK_DBTP:g} dBTP before export"
    )
    recheck_prompt = _fit(
        limit,
        f"Recheck the audio of {input_path} (sha256:{input_sha256}): {recheck_ask}.",
        f"Recheck the audio of {name} (sha256:{input_sha256}): {recheck_ask}.",
        f"Recheck the audio of {name} (sha256:{input_sha256[:16]}): {recheck_ask}.",
    )
    grade_ask = (
        "propose one color or contrast correction, apply it, and show me a before/after A/B review before export"
    )
    grade_prompt = _fit(
        limit,
        f"Adjust the grade of {input_path} (sha256:{input_sha256}): {grade_ask}.",
        f"Adjust the grade of {name} (sha256:{input_sha256}): {grade_ask}.",
        f"Adjust the grade of {name} (sha256:{input_sha256[:16]}): {grade_ask}.",
    )
    actions: list[tuple[str, str]] = []
    if recheck_prompt is not None:
        actions.append(("Recheck audio", recheck_prompt))
    if grade_prompt is not None:
        actions.append(("Adjust grade", grade_prompt))
    return actions
