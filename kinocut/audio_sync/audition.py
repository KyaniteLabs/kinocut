"""One-picture A/B audition, as a multi-audio container or an offline review."""

from __future__ import annotations

import base64
import html
import json
import math
import re
import stat
import tempfile
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from ..errors import MCPVideoError, ProcessingError
from ..film_chemistry_themes import (
    build_all_states_css,
    build_bath_inspector_html,
    build_bath_inspector_js,
    build_brand_fonts_css,
    get_kinocut_wordmark_svg,
    get_lab_crest_svg,
    resolve_active_theme,
)
from ..ffmpeg_helpers import _run_ffmpeg, _run_ffprobe_json
from ..publication import anchored_tree, atomic_output, record_operation_input
from .onsets import _nonnegative

_LOUDNESS = re.compile(r'"input_i"\s*:\s*"(-?(?:\d+(?:\.\d+)?|inf))"')
_RMS = re.compile(r"RMS level dB:\s*(-?(?:\d+(?:\.\d+)?|inf))")
_PEAK = re.compile(r"Peak level dB:\s*(-?(?:\d+(?:\.\d+)?|inf))")
_STATS = "aformat=sample_fmts=dbl,astats=measure_perchannel=none:measure_overall=Peak_level+RMS_level"
_SAMPLE_PEAK_CEILING = -1.0
_PEAK_MARGIN = 0.002
_MATCH_TOLERANCE = 0.075


@dataclass(frozen=True)
class _AudioLevels:
    lufs: float | None
    rms_dbfs: float | None
    peak_dbfs: float

    def level(self, method: str) -> float | None:
        return self.lufs if method == "lufs" else self.rms_dbfs


def _measure_audio(source: str, stream: int = 0) -> _AudioLevels:
    measure = ["-nostdin", "-hide_banner", "-nostats", "-v", "info", "-i", source, "-map", f"0:a:{stream}", "-vn"]
    try:
        log = _run_ffmpeg([*measure, "-af", f"{_STATS},loudnorm=print_format=json", "-f", "null", "-"]).stderr
    except ProcessingError:
        try:
            log = _run_ffmpeg([*measure, "-af", _STATS, "-f", "null", "-"]).stderr
        except ProcessingError:
            raise MCPVideoError(
                "Audition mix input does not contain a readable audio stream",
                code="invalid_audition_audio",
            ) from None
    peak = _PEAK.search(log)
    if peak is None:
        raise MCPVideoError("Could not measure audition audio sample peak", code="audio_measurement_failed")
    return _AudioLevels(_finite_level(_LOUDNESS, log), _finite_level(_RMS, log), float(peak[1]))


def _finite_level(pattern: re.Pattern[str], log: str) -> float | None:
    match = pattern.search(log)
    return value if match and math.isfinite(value := float(match[1])) else None


def _blind_label(index: int) -> str:
    letters = ""
    number = index + 1
    while number:
        number, digit = divmod(number - 1, 26)
        letters = chr(ord("A") + digit) + letters
    return f"Mix {letters}"


def _mix_receipts(mixes, *, blind: bool) -> tuple[list[dict], list[_AudioLevels]]:
    entries = []
    measurements = []
    for index, mix in enumerate(mixes):
        label = mix["label"]
        if not isinstance(label, str) or not label.strip() or "\x00" in label:
            raise MCPVideoError("Mix labels must be nonempty text", code="invalid_parameter")
        source = str(Path(mix["audio_path"]).absolute())
        record_operation_input(source)
        levels = _measure_audio(source)
        measurements.append(levels)
        entries.append(
            {
                "label": label,
                "display_label": _blind_label(index) if blind else label,
                "source": source,
                "measured_lufs": levels.lufs,
                "measured_rms_dbfs": levels.rms_dbfs if levels.lufs is None else None,
                "measurement": "lufs"
                if levels.lufs is not None
                else ("rms_dbfs" if levels.rms_dbfs is not None else "unmeasurable"),
                "measured_sample_peak_dbfs": levels.peak_dbfs if math.isfinite(levels.peak_dbfs) else None,
                "applied_gain_db": 0.0,
            }
        )
    if not entries:
        raise MCPVideoError("Provide at least one audition mix", code="invalid_parameter")
    return entries, measurements


def _headroom_target(requested: float, ceiling: float, *, explicit: bool) -> float:
    if requested > ceiling and explicit:
        raise ValueError("Requested loudness target is unreachable without exceeding the sample-peak ceiling")
    return min(requested, ceiling)


def _render_matched(
    render: Callable[[], list[tuple[str, int]]],
    entries: list[dict],
    sources: list[_AudioLevels],
    receipt: dict,
    *,
    explicit: bool,
) -> None:
    if not receipt["loudness_match"]:
        render()
        return
    method = "rms_dbfs" if any(level.lufs is None and level.rms_dbfs is not None for level in sources) else "lufs"
    audible = [(index, level) for index, source in enumerate(sources) if (level := source.level(method)) is not None]
    if not audible:
        render()
        return
    ceiling = _SAMPLE_PEAK_CEILING - _PEAK_MARGIN
    gain_limits = {index: ceiling - sources[index].peak_dbfs for index, _ in audible}
    target = _headroom_target(
        receipt["target_lufs"], min(level + gain_limits[index] for index, level in audible), explicit=explicit
    )
    for index, level in audible:
        entries[index]["applied_gain_db"] = target - level

    for _ in range(6):
        tracks = render()
        corrections = {}
        next_target = target
        for index, _ in audible:
            source, stream = tracks[index]
            rendered = _measure_audio(source, stream)
            level = rendered.level(method)
            if level is None:
                raise ValueError("Rendered mix could not be measured at the common loudness target")
            error = target - level
            if abs(error) <= _MATCH_TOLERANCE and rendered.peak_dbfs <= _SAMPLE_PEAK_CEILING:
                continue
            gain = entries[index]["applied_gain_db"]
            corrections[index] = error
            next_target = min(next_target, level + min(ceiling - rendered.peak_dbfs, gain_limits[index] - gain))
        if not corrections:
            receipt["matching_measurement"] = method
            receipt["effective_target_lufs"] = target if method == "lufs" else None
            receipt["effective_target_rms_dbfs"] = target if method == "rms_dbfs" else None
            receipt["headroom_limited"] = target < receipt["target_lufs"]
            return
        next_target = _headroom_target(target, next_target, explicit=explicit)
        for index, _ in audible:
            entries[index]["applied_gain_db"] += corrections.get(index, 0.0) + next_target - target
        target = next_target
    raise ValueError("Could not match rendered mixes to a common loudness without exceeding the sample-peak ceiling")


def _volume(entry: dict) -> str:
    return f"volume={entry['applied_gain_db']:.12g}dB:precision=double"


_MP4_COMPATIBLE_VIDEO_CODECS = frozenset({"h264", "hevc", "mpeg4", "av1"})


def _mux(
    video: Path,
    entries: list[dict],
    stage: str,
    *,
    picture_stream: int = 0,
    video_codec: str = "",
    output_suffix: str = ".mkv",
) -> list[tuple[str, int]]:
    args = ["-nostdin", "-v", "error", "-i", str(video)]
    for entry in entries:
        args.extend(["-i", entry["source"]])
    copy_video = output_suffix != ".mp4" or (video_codec.lower() in _MP4_COMPATIBLE_VIDEO_CODECS)
    video_encode_args = (
        ["-c:v", "copy"]
        if copy_video
        else ["-vf", r"pad=iw+mod(iw\,2):ih+mod(ih\,2)", "-c:v", "libx264", "-pix_fmt", "yuv420p"]
    )
    args.extend(
        [
            "-map",
            f"0:{picture_stream}",
            *video_encode_args,
            "-c:a",
            "aac",
            "-b:a",
            "192k",
            "-map_metadata",
            "-1",
            "-map_metadata:s",
            "-1",
            "-map_chapters",
            "-1",
        ]
    )
    for index, entry in enumerate(entries):
        label = entry["display_label"]
        args.extend(
            [
                "-map",
                f"{index + 1}:a:0",
                f"-filter:a:{index}",
                f"asetpts=PTS-STARTPTS,{_volume(entry)}",
                f"-metadata:s:a:{index}",
                f"title={label}",
                f"-metadata:s:a:{index}",
                f"handler_name={label}",
                f"-disposition:a:{index}",
                "default" if index == 0 else "0",
            ]
        )
    _run_ffmpeg([*args, stage])
    return [(stage, index) for index in range(len(entries))]


_AUDITION_CSS = """*{box-sizing:border-box}html,body{max-width:100%;overflow-x:hidden}
body{margin:0;padding:.55rem 1rem 2.65rem;min-height:100vh;background-color:var(--kc-bg-void);color:var(--kc-text);font:400 .88rem/1.45 var(--kc-font-body)}
.kc-audition-shell{position:relative;z-index:2;max-width:1184px;margin:0 auto;display:flex;flex-direction:column;gap:.55rem;min-width:0}
.kc-topbar{position:relative;z-index:30;min-height:54px;padding:.3rem 0 .5rem;display:flex;align-items:center;justify-content:space-between;gap:.75rem;overflow:visible;border:0;border-bottom:1px solid var(--kc-line);border-radius:0;background:transparent;backdrop-filter:none;-webkit-backdrop-filter:none;box-shadow:none}
.kc-brand{display:flex;align-items:center;gap:.65rem;min-width:0}.kc-bath-index{font:600 .78rem/1 var(--kc-font-mono);letter-spacing:.08em;color:var(--kc-cyan);padding:.26rem .42rem;border:1px solid var(--kc-line-hot);border-radius:var(--kc-r-xs);background:rgb(var(--kc-cyan-rgb)/.08);font-variant-numeric:tabular-nums}
.kc-crest-well{width:30px;height:30px;flex:0 0 30px;display:grid;place-items:center;border-radius:var(--kc-radius-sm);color:var(--kc-text);box-shadow:inset 0 1px 0 var(--kc-meniscus-top),0 0 0 1px var(--kc-line)}
.kc-crest-well svg{width:20px;height:20px;display:block}
h1{margin:0;display:inline-flex;align-items:center;gap:.55rem;font:700 1.05rem/1 var(--kc-font-display);letter-spacing:-.01em;white-space:nowrap}.kc-wordmark{display:block;flex:0 0 auto}.kc-bay-tag{font:600 .66rem/1 var(--kc-font-mono);letter-spacing:.12em;text-transform:uppercase;color:var(--kc-muted);padding:.22rem .42rem;border:1px solid var(--kc-line);border-radius:var(--kc-r-xs)}
.kc-badge{font:600 .72rem/1.15 var(--kc-font-mono);padding:.26rem .55rem;border-radius:var(--kc-radius-sm);color:var(--kc-amber);box-shadow:inset 0 0 0 1px rgb(var(--kc-amber-rgb)/.42);white-space:nowrap}
.kc-stage-wrap{position:relative;width:100%;display:flex;justify-content:center}
.kc-stage-wrap::before{content:"";position:absolute;inset:-12px 4% -8px;z-index:0;pointer-events:none;border-radius:24px;background:radial-gradient(ellipse 68% 58% at 50% 48%,rgb(var(--kc-accent-rgb)/.16),transparent 72%);filter:blur(24px);opacity:calc(.28 + .48 * var(--kc-halation))}
.kc-stage-bezel{position:relative;z-index:1;width:100%;padding:0;display:flex;justify-content:center}
.kc-video-well{position:relative;aspect-ratio:16/9;width:100%;max-width:100%;max-height:min(54vh,520px);border-radius:var(--kc-radius);overflow:hidden;background:rgb(var(--kc-depth-tint-rgb-2)/.24);box-shadow:inset 0 1px 0 var(--kc-meniscus-top),0 0 0 1px var(--kc-line)}
.kc-video-well.has-size{width:100%;height:auto;max-width:100%;max-height:min(54vh,520px)}
video{display:block;width:100%;height:100%;object-fit:cover;background:transparent}
.kc-film-rail{position:absolute;top:0;bottom:0;width:32px;z-index:6;pointer-events:none;display:flex;align-items:center;justify-content:center;background:linear-gradient(90deg,rgb(3 5 8/.97),rgb(7 11 16/.95));border-color:rgb(200 220 230/.14);border-style:solid;border-width:0}.kc-film-rail::before{content:"";position:absolute;top:6px;bottom:6px;width:14px;background-image:url("data:image/svg+xml,%3Csvg xmlns='http:%2F%2Fwww.w3.org%2F2000%2Fsvg' width='14' height='28' fill='none'%3E%3Crect x='3' y='8.5' width='8' height='11' rx='2' fill='%23050608' fill-opacity='.88' stroke='%23ffffff' stroke-opacity='.32' stroke-width='.7'/%3E%3C/svg%3E");background-repeat:no-repeat space;background-position:center top;opacity:.88}.kc-film-rail.rail-l{left:0;border-right-width:1px}.kc-film-rail.rail-l::before{left:2px}.kc-film-rail.rail-r{right:0;border-left-width:1px;background:linear-gradient(270deg,rgb(3 5 8/.97),rgb(7 11 16/.95))}.kc-film-rail.rail-r::before{right:2px}.kc-rail-edge{position:relative;z-index:2;writing-mode:vertical-rl;transform:rotate(180deg);font:400 .52rem/1 var(--kc-font-mono);letter-spacing:.14em;color:rgb(var(--kc-accent-rgb)/.88);background:transparent;padding:0;white-space:nowrap}.rail-l .kc-rail-edge{margin-left:14px}.rail-r .kc-rail-edge{margin-right:14px}
[data-kc-mode="light"] .kc-film-rail{background:linear-gradient(90deg,rgb(228 237 242/.97),rgb(238 244 248/.95));border-color:rgb(27 45 56/.24)}[data-kc-mode="light"] .kc-film-rail.rail-r{background:linear-gradient(270deg,rgb(228 237 242/.97),rgb(238 244 248/.95))}[data-kc-mode="light"] .kc-film-rail::before{background-image:url("data:image/svg+xml,%3Csvg xmlns='http:%2F%2Fwww.w3.org%2F2000%2Fsvg' width='14' height='28' fill='none'%3E%3Crect x='3' y='8.5' width='8' height='11' rx='2' fill='%23eef4f7' fill-opacity='.94' stroke='%231b2d38' stroke-opacity='.42' stroke-width='.7'/%3E%3C/svg%3E");opacity:.95}[data-kc-mode="light"] .kc-rail-edge{color:var(--kc-accent);background:transparent}
.kc-gate-optics{position:absolute;inset:10px 44px 58px 44px;z-index:5;pointer-events:none;color:var(--kc-accent);display:flex;align-items:center;justify-content:center}.kc-gate-reticle-svg{width:100%;height:100%;display:block}
.kc-gate-hud{position:absolute;top:8px;left:50%;transform:translateX(-50%);font:400 .66rem/1 var(--kc-font-mono);letter-spacing:.1em;color:var(--kc-text);background:rgb(var(--kc-depth-tint-rgb)/.58);backdrop-filter:blur(8px) saturate(160%);-webkit-backdrop-filter:blur(8px) saturate(160%);padding:4px 9px;border-radius:6px;box-shadow:inset 0 0 0 1px var(--kc-line);white-space:nowrap}[data-kc-mode="light"] .kc-gate-hud{background:rgb(255 253 249/.84)}
.kc-topbar .kc-inspector-popover{right:48px;padding:0}
.kc-transport-dock{position:absolute;left:32px;right:32px;bottom:0;z-index:6;padding:.46rem .85rem;border-radius:0;border-top:1px solid var(--kc-line-strong);display:flex;align-items:center;gap:.45rem;background:linear-gradient(180deg,rgb(var(--kc-depth-tint-rgb)/.36),rgb(var(--kc-depth-tint-rgb-2)/.44));backdrop-filter:blur(8px) saturate(180%);-webkit-backdrop-filter:blur(8px) saturate(180%);box-shadow:inset 0 1px 0 var(--kc-meniscus-top);transition:opacity 200ms var(--kc-ease-out),transform 200ms var(--kc-ease-out)}
.kc-transport-dock button{background:rgb(var(--kc-depth-tint-rgb)/.68);border-color:var(--kc-line-strong)}
.kc-transport-dock button:hover{border-color:var(--kc-accent);background:linear-gradient(180deg,rgb(var(--kc-accent-rgb)/.18),rgb(var(--kc-accent-rgb)/.10)),rgb(var(--kc-depth-tint-rgb)/.74)}
.kc-transport-dock button.kc-primary{background:linear-gradient(180deg,rgb(var(--kc-accent-rgb)/.18),rgb(var(--kc-accent-rgb)/.08)),rgb(var(--kc-depth-tint-rgb)/.74);border-color:var(--kc-accent)}
.kc-transport-dock button.kc-primary:hover{background:linear-gradient(180deg,rgb(var(--kc-accent-rgb)/.24),rgb(var(--kc-accent-rgb)/.12)),rgb(var(--kc-depth-tint-rgb)/.76)}
[data-kc-mode="light"] .kc-transport-dock{background:linear-gradient(180deg,rgb(24 20 15/.18),rgb(18 15 12/.28));backdrop-filter:blur(10px) saturate(145%);-webkit-backdrop-filter:blur(10px) saturate(145%);box-shadow:inset 0 1px 0 rgb(255 252 244/.42)}
[data-kc-mode="light"] .kc-transport-dock .kc-range{background:rgb(22 18 14/.84);box-shadow:0 0 0 1px rgb(255 253 248/.84)}
[data-kc-mode="light"] .kc-transport-dock button{background:rgb(255 253 249/.92);border-color:var(--kc-line-strong);color:var(--kc-text)}
[data-kc-mode="light"] .kc-transport-dock button:hover{background:rgb(255 253 249/.97);border-color:var(--kc-accent)}
[data-kc-mode="light"] .kc-transport-dock button.kc-primary{background:var(--kc-action);border-color:var(--kc-action);color:var(--kc-action-ink);font-weight:600}
[data-kc-mode="light"] .kc-transport-dock button.kc-primary:hover{background:var(--kc-action-hi);border-color:var(--kc-action-hi)}
.kc-video-well.is-playing.is-idle .kc-transport-dock{opacity:0;transform:translateY(5px);pointer-events:none}
.kc-video-well:hover .kc-transport-dock,.kc-video-well:focus-within .kc-transport-dock,.kc-video-well:not(.is-playing) .kc-transport-dock{opacity:1;transform:translateY(0);pointer-events:auto}
.kc-scrub-wrap{flex:1 1 160px;min-width:90px;display:flex;align-items:center}
.kc-tc{font:400 .78rem/1 var(--kc-font-mono);font-variant-numeric:tabular-nums;-webkit-font-smoothing:antialiased;color:var(--kc-text);background:rgb(var(--kc-depth-tint-rgb)/.64);padding:.36rem .56rem;border-radius:var(--kc-radius-sm);box-shadow:inset 0 0 0 1px var(--kc-line);min-width:6.8rem;text-align:center;white-space:nowrap}
[data-kc-mode="light"] .kc-tc{background:rgb(255 253 249/.86);box-shadow:inset 0 0 0 1px var(--kc-line-strong)}
.kc-deck-card{position:relative;z-index:2;overflow:hidden;padding:.75rem .85rem;border-radius:var(--kc-radius);display:flex;flex-direction:column;gap:.65rem;min-width:0;box-shadow:inset 0 1px 0 var(--kc-meniscus-top),0 0 0 1px var(--kc-line)}.kc-deck-card>*:not(.kc-gate-spill){position:relative;z-index:2}
.kc-deck-head{display:flex;flex-wrap:wrap;align-items:center;justify-content:space-between;gap:.6rem}
.kc-deck-title{margin:0;font:500 .94rem/1.15 var(--kc-font-display);letter-spacing:-.01em;color:var(--kc-text)}
.kc-controls{display:inline-flex;flex-wrap:wrap;gap:.5rem;align-items:center}
label{display:inline-flex;align-items:center;gap:.38rem;font:500 .78rem var(--kc-font-body);color:var(--kc-muted);min-height:40px}
button,select{min-height:40px;font:500 .8rem var(--kc-font-body);padding:.36rem .78rem;border-radius:var(--kc-radius-sm);border:1px solid var(--kc-line);background:rgb(var(--kc-depth-tint-rgb)/.28);color:var(--kc-text);cursor:pointer;backdrop-filter:blur(12px) saturate(155%);-webkit-backdrop-filter:blur(12px) saturate(155%);box-shadow:inset 0 1px 0 var(--kc-meniscus-top);transition:border-color 150ms var(--kc-ease-out),background 150ms var(--kc-ease-out)}
.kc-icon-btn{min-width:44px;min-height:44px;padding:0 .72rem;display:inline-flex;align-items:center;justify-content:center;font-weight:600}
button:hover{border-color:var(--kc-accent);background:rgb(var(--kc-accent-rgb)/.14)}
button#enable,button.kc-primary{min-height:44px;border-color:var(--kc-accent);background:linear-gradient(180deg,rgb(var(--kc-accent-rgb)/.24),rgb(var(--kc-accent-rgb)/.11));color:var(--kc-text);font-weight:600}
button#enable:hover,button.kc-primary:hover{background:linear-gradient(180deg,rgb(var(--kc-accent-rgb)/.32),rgb(var(--kc-accent-rgb)/.17))}
button:focus-visible,input:focus-visible{outline:2px solid var(--kc-accent);outline-offset:2px}
#status{margin:0;font:500 .76rem var(--kc-font-body);color:var(--kc-muted);white-space:nowrap;overflow:hidden;text-overflow:ellipsis;max-width:300px}
.kc-lanes{display:flex;flex-direction:column;gap:.5rem;min-width:0}
.kc-lane{display:grid;grid-template-columns:168px minmax(0,1fr) 124px;align-items:center;gap:.65rem;padding:.45rem .65rem;border-radius:var(--kc-radius-sm);border:1px solid var(--kc-line);background:rgb(var(--kc-depth-tint-rgb-2)/.20);transition:border-color 150ms var(--kc-ease-out),background 150ms var(--kc-ease-out)}
.kc-lane.is-active{border-color:var(--kc-accent);background:linear-gradient(90deg,rgb(var(--kc-accent-rgb)/.14),rgb(var(--kc-depth-tint-rgb-2)/.20))}
.kc-track-btn{display:flex;align-items:center;gap:.5rem;min-height:44px;width:100%;text-align:left;padding:.35rem .55rem;border:0;border-radius:var(--kc-radius-sm);background:transparent;box-shadow:none;backdrop-filter:none;-webkit-backdrop-filter:none}
.kc-track-btn:hover{background:rgb(var(--kc-accent-rgb)/.10)}
.kc-track-meta{display:flex;flex-direction:column;gap:2px;min-width:0}
.kc-track-name{font:600 .82rem/1.1 var(--kc-font-body);color:var(--kc-text);white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.kc-track-sub{font:500 .72rem/1.1 var(--kc-font-body);color:var(--kc-dim);white-space:nowrap}
.kc-led{width:7px;height:7px;flex:0 0 7px;border-radius:50%;background:var(--kc-dim);transition:background 180ms var(--kc-ease-out),box-shadow 180ms var(--kc-ease-out)}
.kc-led.is-live{background:var(--kc-mint);box-shadow:0 0 8px var(--kc-mint)}
.kc-wave-wrap{position:relative;height:46px;border-radius:var(--kc-radius-sm);overflow:hidden;background:rgb(var(--kc-depth-tint-rgb-2)/.32);box-shadow:inset 0 0 0 1px var(--kc-line);cursor:pointer}
.kc-wave-canvas{display:block;width:100%;height:100%}
.kc-wave-playhead{position:absolute;top:0;bottom:0;left:0%;width:1.5px;background:var(--kc-accent);box-shadow:0 0 6px rgb(var(--kc-accent-rgb)/.65);pointer-events:none}
.kc-meter-col{display:flex;flex-direction:column;gap:4px;min-width:0}
.kc-meter-track{height:8px;width:100%;border-radius:3px;overflow:hidden;background:rgb(var(--kc-depth-tint-rgb-2)/.44);box-shadow:inset 0 0 0 1px var(--kc-line)}
.kc-meter-fill{height:100%;width:4%;background:linear-gradient(90deg,var(--kc-mint),var(--kc-cyan),var(--kc-amber));transition:width 80ms linear}.kc-lane:not(.is-active) .kc-meter-fill{opacity:.72}
.kc-meter-db{font:500 .74rem/1 var(--kc-font-body);color:var(--kc-muted);font-variant-numeric:tabular-nums;text-align:right;white-space:nowrap}
.kc-inspector-trigger{background:rgb(var(--kc-depth-tint-rgb-2)/.28);border:1px solid var(--kc-line)}
.kc-bottom-rail{position:fixed;left:0;right:0;bottom:0;z-index:25;height:30px;padding:0 1rem;border-top:1px solid var(--kc-line);display:flex;align-items:center;justify-content:space-between;gap:.6rem;font:400 .72rem/1 var(--kc-font-body);color:var(--kc-muted)}
.kc-rail-group{display:inline-flex;align-items:center;gap:.45rem;white-space:nowrap}.kc-rail-strong{color:var(--kc-text);font-weight:500}
[data-kc-solid="true"] .kc-film-rail,[data-kc-solid="true"] .kc-gate-optics{display:none!important}[data-kc-solid="true"] .kc-transport-dock{left:0!important;right:0!important}[data-kc-solid="true"] button,[data-kc-solid="true"] select,[data-kc-solid="true"] .kc-transport-dock,[data-kc-solid="true"] .kc-tc,[data-kc-solid="true"] .kc-gate-hud{background:var(--kc-surface-1)!important;backdrop-filter:none!important;-webkit-backdrop-filter:none!important}
@media (max-width:760px){.kc-film-rail,.kc-gate-optics{display:none}.kc-lane{grid-template-columns:minmax(0,1fr);gap:.45rem}.kc-meter-col{flex-direction:row;align-items:center}.kc-meter-db{min-width:4.4rem}.kc-video-well.has-size{height:auto;width:100%}.kc-transport-dock{position:static;left:0;right:0;flex-wrap:wrap;margin-top:.45rem;border-radius:var(--kc-radius);border:1px solid var(--kc-line-strong)}.kc-video-well.is-playing.is-idle .kc-transport-dock{opacity:1;transform:none;pointer-events:auto}}
@media (max-width:600px){body{padding:.45rem .45rem 3.4rem}.kc-topbar{flex-wrap:wrap}#status{max-width:none}.kc-bottom-rail{height:auto;padding:.35rem .55rem;flex-wrap:wrap;font-size:.68rem}}
@media (prefers-reduced-transparency:reduce){.kc-film-rail,.kc-gate-optics{display:none!important}.kc-transport-dock{left:0!important;right:0!important}button,select,.kc-transport-dock,.kc-tc,.kc-gate-hud{background:Canvas!important;color:CanvasText!important;backdrop-filter:none!important;-webkit-backdrop-filter:none!important;box-shadow:0 0 0 1px CanvasText!important}}
@media (forced-colors:active){.kc-led.is-live{box-shadow:none;border:1px solid CanvasText}.kc-film-rail,.kc-gate-optics{display:none!important}.kc-transport-dock{left:0!important;right:0!important}.kc-lane,.kc-badge,.kc-transport-dock,.kc-tc,.kc-gate-hud{background:Canvas!important;color:CanvasText!important;border:1px solid CanvasText!important;backdrop-filter:none!important;-webkit-backdrop-filter:none!important;box-shadow:none!important}button,select{background:ButtonFace!important;color:ButtonText!important;border:1px solid ButtonText!important;backdrop-filter:none!important;-webkit-backdrop-filter:none!important;box-shadow:none!important}}
""".strip()

_PLAYER = """
const picture = document.querySelector('video'); const picker = document.querySelector('select'); const enable = document.querySelector('#enable'); const loop = document.querySelector('#loop');
const status = document.querySelector('#status'); const [loopStart, loopEnd] = JSON.parse(document.querySelector('#loop-range').textContent); const tracks = [...document.querySelectorAll('.track')];
let context, masterGain, buffers, gains, analysers = [], voices = [], anchor, flowing = false, muted = false, idleTimer = null, meterBufs = [], peaksByMix = [];
const byId = (id) => (typeof document !== 'undefined' && typeof document.getElementById === 'function' ? document.getElementById(id) : null);
const qAll = (sel) => (typeof document !== 'undefined' && typeof document.querySelectorAll === 'function' ? [...document.querySelectorAll(sel)] : []);
const fmtTc = (sec) => { const s = Number.isFinite(sec) && sec > 0 ? sec : 0, w = Math.floor(s); return [Math.floor(w / 3600), Math.floor((w % 3600) / 60), w % 60, Math.floor((s - w) * 24)].map(n => String(n).padStart(2, '0')).join(':'); };
function fallbackPeaks(idx, seedLen) {
  const out = [];
  for (let i = 0; i < 280; i++) {
    const t = i / 280;
    const base = Math.abs(Math.sin(t * 19 + idx * 1.9 + seedLen * 0.001)) * 0.50 + Math.abs(Math.cos(t * 47 + idx * 2.7)) * 0.30;
    const hi = Math.min(0.96, Math.max(0.10, base * (0.85 + 0.25 * Math.sin(i * 0.41 + idx))));
    const lo = Math.min(0.88, Math.max(0.08, base * (0.68 + 0.24 * Math.cos(i * 0.53 + idx * 1.4))));
    out.push({ hi, lo });
  }
  return out;
}
function drawWave(canvas, peaks, active, progress) {
  if (!canvas || typeof canvas.getContext !== 'function') return;
  const ctx2d = canvas.getContext('2d'); if (!ctx2d) return;
  const w = canvas.width || 720, h = canvas.height || 52, mid = h * 0.54, arr = (peaks && peaks.length) ? peaks : fallbackPeaks(0, 280), n = arr.length;
  const maxUp = h * 0.45, maxDn = h * 0.40, stepX = n > 1 ? w / (n - 1) : w;
  ctx2d.clearRect(0, 0, w, h);
  const root = typeof document !== 'undefined' && document.documentElement;
  const cs = typeof getComputedStyle === 'function' && root ? getComputedStyle(root) : null;
  const acc = (cs && cs.getPropertyValue('--kc-accent').trim()) || 'currentColor';
  const dim = (cs && cs.getPropertyValue('--kc-muted').trim()) || 'silver';
  ctx2d.fillStyle = dim; ctx2d.globalAlpha = 0.14; ctx2d.fillRect(0, Math.round(mid), w, 1);
  const trace = () => {
    ctx2d.beginPath();
    for (let i = 0; i < n; i++) {
      const p = arr[i], hi = typeof p === 'number' ? p : p.hi;
      const x = i * stepX, y = mid - Math.max(1.2, hi * maxUp);
      if (i === 0) ctx2d.moveTo(x, y); else ctx2d.lineTo(x, y);
    }
    for (let i = n - 1; i >= 0; i--) {
      const p = arr[i], lo = typeof p === 'number' ? p * 0.78 : p.lo;
      ctx2d.lineTo(i * stepX, mid + Math.max(1.0, lo * maxDn));
    }
    ctx2d.closePath();
  };
  ctx2d.save(); trace();
  ctx2d.fillStyle = dim; ctx2d.globalAlpha = active ? 0.30 : 0.24; ctx2d.fill();
  ctx2d.strokeStyle = dim; ctx2d.globalAlpha = active ? 0.56 : 0.42; ctx2d.lineWidth = 0.9; ctx2d.stroke();
  ctx2d.restore();
  if (progress > 0) {
    ctx2d.save(); ctx2d.beginPath(); ctx2d.rect(0, 0, Math.min(w, w * progress), h); ctx2d.clip();
    trace();
    ctx2d.fillStyle = active ? acc : dim; ctx2d.globalAlpha = active ? 0.78 : 0.42; ctx2d.fill();
    ctx2d.strokeStyle = active ? acc : dim; ctx2d.globalAlpha = active ? 0.98 : 0.62; ctx2d.lineWidth = 1.05; ctx2d.stroke();
    ctx2d.restore();
  }
  ctx2d.globalAlpha = 1;
}
function computeBufferPeaks(buf, bins) {
  if (!buf || typeof buf.getChannelData !== 'function') return fallbackPeaks(0, 1);
  const chs = Math.max(1, buf.numberOfChannels || 1), len = buf.length || 0, step = Math.max(1, Math.floor(len / bins)), out = [];
  const data = []; for (let c = 0; c < chs; c++) data.push(buf.getChannelData(c));
  for (let i = 0; i < bins; i++) {
    let maxPos = 0, maxNeg = 0, s0 = i * step, s1 = Math.min(len, s0 + step), stride = Math.max(1, Math.floor((s1 - s0) / 384));
    for (let j = s0; j < s1; j += stride) {
      for (let c = 0; c < chs; c++) {
        const v = data[c][j] || 0;
        if (v > maxPos) maxPos = v;
        else if (-v > maxNeg) maxNeg = -v;
      }
    }
    const hi = Math.max(0.035, Math.min(1, Math.pow(maxPos, 0.72)));
    const lo = Math.max(0.030, Math.min(1, Math.pow(maxNeg, 0.72)));
    out.push({ hi, lo });
  }
  return out;
}
function redrawAllWaves() {
  const dur = picture && Number.isFinite(picture.duration) && picture.duration > 0 ? picture.duration : 1;
  const prog = Math.min(1, Math.max(0, (picture.currentTime || 0) / dur));
  const idx = picker ? (picker.selectedIndex || 0) : 0;
  qAll('.kc-wave-canvas').forEach((cv, i) => { if (cv && cv.getContext) drawWave(cv, peaksByMix[i] || fallbackPeaks(i, 280), i === idx, prog); });
  qAll('.kc-wave-playhead').forEach((ph) => { if (ph && ph.style) ph.style.left = (prog * 100).toFixed(2) + '%'; });
}
function syncDeckUi() {
  const idx = picker ? (picker.selectedIndex || 0) : 0;
  const rMix = byId('railMix'); if (rMix && picker && picker.options && picker.options[idx]) rMix.textContent = picker.options[idx].textContent;
  const rLed = byId('railLed'); if (rLed && rLed.classList) rLed.classList.toggle('is-live', flowing);
  qAll('.kc-lane').forEach((lane, i) => { if (lane && lane.classList) lane.classList.toggle('is-active', i === idx); });
  qAll('.kc-track-btn').forEach((card, i) => { const active = i === idx; if (card && card.setAttribute) card.setAttribute('aria-pressed', active ? 'true' : 'false'); const led = card && card.querySelector ? card.querySelector('.kc-led') : null; if (led && led.classList) led.classList.toggle('is-live', active && flowing); });
  const root = typeof document !== 'undefined' && document.documentElement;
  const sys = (root && root.dataset && root.dataset.kcTheme) || 'ecn2-bath';
  const rf = byId('railFormula'); const map = {'silver-halide':'Ag · CaCO₃ · Optical Calcite','ecn2-bath':'Basalt · Cyan / Amber / Magenta','safelight-fixer':'650nm · Basalt / Gate Magenta'};
  if (rf && map[sys]) rf.textContent = map[sys];
  const rd = byId('railDensity'), pSl = byId('kcPresenceSlider'); if (rd && pSl) rd.textContent = Math.round(Number(pSl.value || 0.68) * 100) + '%';
  const tCrest = byId('kcTriggerCrest'), brandCrest = typeof document !== 'undefined' && typeof document.querySelector === 'function' ? document.querySelector('.kc-crest-well') : null;
  if (tCrest && brandCrest && tCrest.innerHTML) brandCrest.innerHTML = tCrest.innerHTML;
  const pp = byId('playPause'); if (pp) pp.textContent = picture.paused ? 'Play' : 'Pause';
  redrawAllWaves();
}
function updateTransport() {
  const cur = picture.currentTime || 0, dur = Number.isFinite(picture.duration) ? picture.duration : 0;
  const tc = byId('auditionTc'); if (tc) tc.textContent = fmtTc(cur);
  const sc = byId('auditionScrub'); if (sc && dur > 0) { sc.max = String(dur); sc.value = String(cur); }
  const gh = byId('audGateHud'); if (gh) gh.textContent = 'GATE 1.85:1 · 180° · FRM ' + String(Math.floor(cur * 24)).padStart(4, '0') + ' / ' + String(Math.max(1, Math.floor(dur * 24))).padStart(4, '0');
}
function updateMeters() {
  const idx = picker ? (picker.selectedIndex || 0) : 0;
  qAll('.kc-meter-fill').forEach((bar, i) => {
    const dbEl = byId('meterDb' + i); if (!bar || !bar.style) return;
    if (!flowing || muted || !analysers[i] || !meterBufs[i]) {
      const lufs = Number(bar.dataset && bar.dataset.lufs);
      const restPct = Number.isFinite(lufs) ? Math.max(10, Math.min(96, ((lufs + 36) / 36) * 100)) : 28;
      bar.style.width = restPct.toFixed(1) + '%';
      if (dbEl && !flowing) dbEl.textContent = dbEl.dataset && dbEl.dataset.baseDb ? dbEl.dataset.baseDb : '-- dB';
      return;
    }
    analysers[i].getByteTimeDomainData(meterBufs[i]);
    let sum = 0, peak = 0; for (let j = 0; j < meterBufs[i].length; j++) { const v = (meterBufs[i][j] - 128) / 128; sum += v * v; if (Math.abs(v) > peak) peak = Math.abs(v); }
    const rms = Math.sqrt(sum / meterBufs[i].length), db = rms > 1e-4 ? 20 * Math.log10(rms) : -60;
    const pct = Math.max(2, Math.min(100, ((db + 60) / 60) * 100));
    bar.style.width = (i === idx ? pct : Math.min(pct * 0.45, 45)).toFixed(1) + '%';
    if (dbEl) dbEl.textContent = db <= -59 ? '\u2212\u221e dB' : (db < 0 ? '\u2212' + Math.abs(db).toFixed(1) : db.toFixed(1)) + ' dB';
  });
}
function selectMix() { gains?.forEach((bus, index) => bus.gain.setValueAtTime(Number(index === picker.selectedIndex), context.currentTime)); syncDeckUi(); }
function stopVoices() { voices.forEach(voice => { voice.stop(); voice.disconnect(); }); voices = []; anchor = undefined; }
function startVoices() {
  stopVoices(); const rate = picture.playbackRate; if (!buffers || !flowing || picture.paused || picture.seeking || rate <= 0) return;
  const when = context.currentTime + 0.01, mediaTime = picture.currentTime + 0.01 * rate; anchor = {when, mediaTime, rate};
  buffers.forEach((buffer, index) => { if (mediaTime >= buffer.duration) return; const voice = context.createBufferSource(); voice.buffer = buffer; voice.playbackRate.value = rate; voice.connect(gains[index]); voice.start(when, mediaTime); voices.push(voice); });
}
function wakeDock() {
  const well = byId('videoWell'); if (!well || !well.classList) return; well.classList.remove('is-idle');
  if (idleTimer !== null && typeof clearTimeout === 'function') { clearTimeout(idleTimer); idleTimer = null; }
  if (!picture.paused && typeof setTimeout === 'function') idleTimer = setTimeout(() => well.classList.add('is-idle'), 2400);
}
function tick() {
  if (flowing && !picture.paused && !picture.seeking) {
    if (loop.checked && (picture.currentTime >= loopEnd || picture.currentTime < loopStart)) picture.currentTime = loopStart;
    else if (anchor) { const expected = anchor.mediaTime + (context.currentTime - anchor.when) * anchor.rate; if (Math.abs(expected - picture.currentTime) > 0.025) startVoices(); }
  }
  updateTransport(); redrawAllWaves(); updateMeters(); requestAnimationFrame(tick);
}
async function enableAudioAndPlay() {
  if (enable) enable.disabled = true; if (status) { status.hidden = false; status.textContent = 'Loading mixes…'; }
  try {
    context ??= new AudioContext(); await context.resume();
    if (!masterGain && typeof context.createGain === 'function') { masterGain = context.createGain(); masterGain.connect(context.destination); }
    buffers ??= await Promise.all(tracks.map(track => { const payload = track.textContent.replace(/^data:[^;]+;base64,/, ''); const bytes = Uint8Array.from(atob(payload), character => character.charCodeAt(0)); return context.decodeAudioData(bytes.buffer); }));
    peaksByMix = buffers.map(b => computeBufferPeaks(b, 280));
    gains ??= buffers.map((_, i) => {
      const bus = context.createGain();
      if (typeof context.createAnalyser === 'function') { const an = context.createAnalyser(); an.fftSize = 256; bus.connect(an); an.connect(masterGain || context.destination); analysers[i] = an; meterBufs[i] = new Uint8Array(an.frequencyBinCount); }
      else bus.connect(masterGain || context.destination);
      return bus;
    });
    selectMix(); if (picture.paused) await picture.play(); else startVoices();
    if (status) status.textContent = 'Ready'; if (enable) enable.hidden = true;
  } catch (error) { if (status) status.textContent = 'Could not start audition audio: ' + error.message; if (enable) enable.disabled = false; }
}
enable.addEventListener('click', enableAudioAndPlay); picker.addEventListener('change', selectMix);
picture.addEventListener('playing', () => { flowing = true; startVoices(); const w = byId('videoWell'); if (w && w.classList) w.classList.add('is-playing'); wakeDock(); syncDeckUi(); });
for (const name of ['waiting', 'pause']) picture.addEventListener(name, () => { flowing = false; stopVoices(); const w = byId('videoWell'); if (w && w.classList) { w.classList.remove('is-playing'); w.classList.remove('is-idle'); } syncDeckUi(); });
picture.addEventListener('ended', () => { flowing = false; stopVoices(); syncDeckUi(); if (loop.checked && loopStart < picture.duration) { picture.currentTime = loopStart; picture.play().catch(error => { if (status) status.textContent = error.message; }); } });
picture.addEventListener('seeking', stopVoices); for (const name of ['seeked', 'ratechange']) picture.addEventListener(name, startVoices);
if (loopStart === null) { loop.disabled = true; if (loop.parentElement) loop.parentElement.hidden = true; }
function setMuted(next) { muted = !!next; if (masterGain && masterGain.gain && context) masterGain.gain.setValueAtTime(muted ? 0 : 1, context.currentTime); const mb = byId('muteBtn'); if (mb) { mb.textContent = muted ? 'Unmute' : 'Mute'; if (mb.setAttribute) mb.setAttribute('aria-pressed', muted ? 'true' : 'false'); } }
if (typeof document.getElementById === 'function' && typeof document.querySelectorAll === 'function') {
  tracks.forEach((tr, i) => { peaksByMix[i] = fallbackPeaks(i, (tr.textContent || '').length); });
  if (typeof OfflineAudioContext !== 'undefined' || typeof webkitOfflineAudioContext !== 'undefined') {
    const OffCtx = typeof OfflineAudioContext !== 'undefined' ? OfflineAudioContext : webkitOfflineAudioContext;
    const dec = new OffCtx(1, 1, 44100);
    tracks.forEach((tr, i) => {
      try {
        const payload = tr.textContent.replace(/^data:[^;]+;base64,/, '');
        const bytes = Uint8Array.from(atob(payload), ch => ch.charCodeAt(0));
        dec.decodeAudioData(bytes.buffer.slice(0)).then(buf => {
          peaksByMix[i] = computeBufferPeaks(buf, 280);
          window.__kcWavesDecoded = (window.__kcWavesDecoded || 0) + 1;
          redrawAllWaves();
        }).catch(() => {});
      } catch (_) {}
    });
  }
  picture.addEventListener('loadedmetadata', () => { const w = byId('videoWell'); if (w && w.style && picture.videoWidth > 0 && picture.videoHeight > 0) { w.style.aspectRatio = picture.videoWidth + ' / ' + picture.videoHeight; if (w.classList) w.classList.add('has-size'); } updateTransport(); redrawAllWaves(); });
  const wEl = byId('videoWell'); if (wEl && wEl.addEventListener) { wEl.addEventListener('pointermove', wakeDock); wEl.addEventListener('mouseenter', wakeDock); }
  const pp = byId('playPause'); if (pp && pp.addEventListener) pp.addEventListener('click', () => { if (!buffers && enable && !enable.hidden) enableAudioAndPlay(); else if (picture.paused) picture.play(); else picture.pause(); });
  const mb = byId('muteBtn'); if (mb && mb.addEventListener) mb.addEventListener('click', () => setMuted(!muted));
  const sc = byId('auditionScrub'); if (sc && sc.addEventListener) sc.addEventListener('input', () => { if (Number.isFinite(picture.duration)) { picture.currentTime = Math.max(0, Number(sc.value || 0)); redrawAllWaves(); } });
  qAll('.kc-track-btn').forEach((btn, i) => { if (btn && btn.addEventListener) btn.addEventListener('click', () => { if (picker) picker.selectedIndex = i; selectMix(); }); });
  qAll('.kc-wave-wrap').forEach((wrap, i) => { if (wrap && wrap.addEventListener) wrap.addEventListener('click', (ev) => { if (picker) picker.selectedIndex = i; selectMix(); if (wrap.getBoundingClientRect && Number.isFinite(picture.duration) && picture.duration > 0) { const r = wrap.getBoundingClientRect(); if (r.width > 0) picture.currentTime = Math.max(0, Math.min(1, (ev.clientX - r.left) / r.width)) * picture.duration; } }); });
  if (typeof document.addEventListener === 'function') {
    document.addEventListener('click', syncDeckUi); document.addEventListener('input', syncDeckUi);
    document.addEventListener('keydown', (ev) => { const tag = ev && ev.target && ev.target.tagName ? ev.target.tagName.toLowerCase() : ''; if (tag === 'input' || tag === 'textarea' || tag === 'select') return; if (ev.key === ' ') { if (ev.preventDefault) ev.preventDefault(); if (picture.paused) { if (!buffers && enable && !enable.hidden) enableAudioAndPlay(); else picture.play(); } else picture.pause(); } else if (ev.key >= '1' && ev.key <= '9') { const n = Number(ev.key) - 1; if (picker && picker.options && n < picker.options.length) { picker.selectedIndex = n; selectMix(); } } else if (ev.key === 'm' || ev.key === 'M') setMuted(!muted); });
  }
  syncDeckUi();
}
requestAnimationFrame(tick);
__BATH_INSPECTOR_JS__
"""


def _write_encoded_track(page, track: Path) -> None:
    """Embed compact AAC/M4A inline when FFmpeg is available; fall back to WAV."""
    source = track
    mime = "audio/wav"
    with tempfile.TemporaryDirectory(prefix="kinocut-audition-") as tmpdir:
        compact = Path(tmpdir) / "track.m4a"
        try:
            _run_ffmpeg(
                [
                    "-nostdin",
                    "-v",
                    "error",
                    "-i",
                    str(track),
                    "-vn",
                    "-map_metadata",
                    "-1",
                    "-c:a",
                    "aac",
                    "-b:a",
                    "128k",
                    "-movflags",
                    "+faststart",
                    str(compact),
                ]
            )
            if compact.is_file() and compact.stat().st_size > 0:
                source = compact
                mime = "audio/mp4"
        except (MCPVideoError, OSError):
            source = track
            mime = "audio/wav"
        page.write(f'<script class="track" type="application/octet-stream">data:{mime};base64,')
        with source.open("rb") as audio:
            while chunk := audio.read(3 * 16384):
                page.write(base64.b64encode(chunk).decode("ascii"))
        page.write("</script>\n")


def _build_track_console_html(entries: list[dict]) -> str:
    lanes = []
    for idx, entry in enumerate(entries):
        label = html.escape(entry["display_label"])
        pressed = "true" if idx == 0 else "false"
        active_cls = " is-active" if idx == 0 else ""
        lufs = entry.get("measured_lufs")
        rms = entry.get("measured_rms_dbfs")
        base_db = (
            f"{lufs:.1f} LUFS".replace("-", "\u2212")
            if isinstance(lufs, (int, float))
            else (f"{rms:.1f} dB".replace("-", "\u2212") if isinstance(rms, (int, float)) else "-- dB")
        )
        lanes.append(
            f'<div class="kc-lane{active_cls}">'
            f'<button type="button" class="kc-track-btn" aria-pressed="{pressed}" title="Listen to {label} ({idx + 1})">'
            '<span class="kc-led" aria-hidden="true"></span>'
            '<span class="kc-track-meta">'
            f'<span class="kc-track-name">{label}</span>'
            f'<span class="kc-track-sub">Stem {idx + 1}</span></span></button>'
            f'<div class="kc-wave-wrap" role="button" tabindex="0" aria-label="Seek and audition {label}">'
            '<canvas class="kc-wave-canvas" width="720" height="52" aria-hidden="true"></canvas>'
            '<span class="kc-wave-playhead" aria-hidden="true"></span></div>'
            '<div class="kc-meter-col">'
            f'<div class="kc-meter-track" aria-hidden="true"><div class="kc-meter-fill" data-lufs="{lufs if isinstance(lufs, (int, float)) else ""}"></div></div>'
            f'<span id="meterDb{idx}" class="kc-meter-db" data-base-db="{html.escape(base_db)}">{html.escape(base_db)}</span>'
            "</div></div>"
        )
    return f'<div class="kc-lanes" role="group" aria-label="Audio mix waveform lanes">{"".join(lanes)}</div>'


def _write_page(
    path: Path, picture: str, entries: list[dict], tracks: list[Path], loop: list, live_src: str = ""
) -> None:
    resolved = resolve_active_theme()
    sys_id, pol, spec = resolved["system"], resolved["resolved_polarity"], resolved["spec"]
    pres, hala, solid = float(resolved["presence"]), float(resolved["halation"]), bool(resolved["solid"])
    solid_attr = ' data-kc-solid="true"' if solid else ""
    inspector = build_bath_inspector_html(
        active_system=sys_id, active_polarity=pol, presence=pres, halation=hala, solid=solid
    )
    crest = get_lab_crest_svg(sys_id, 18)
    first_mix = html.escape(entries[0]["display_label"]) if entries else "None"
    loop_badge = f"Loop {loop[0]:.2f}s-{loop[1]:.2f}s" if loop[0] is not None and loop[1] is not None else "Full cut"
    player_js = _PLAYER.replace("__BATH_INSPECTOR_JS__", build_bath_inspector_js(live_src))
    options = "".join(f"<option>{html.escape(entry['display_label'])}</option>" for entry in entries)
    with path.open("w", encoding="utf-8") as page:
        page.write(
            f'<!doctype html><html lang="en" data-kc-theme="{sys_id}" data-kc-mode="{pol}"{solid_attr}>'
            '<head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">'
            f"<title>Mix audition</title><style>\n{build_brand_fonts_css()}\n{build_all_states_css()}\n{_AUDITION_CSS}\n</style></head>"
            '<body class="kc-weave"><div class="kc-bay-playhead" aria-hidden="true"></div><div class="kc-darkroom-plate" aria-hidden="true"></div>'
            '<div class="kc-film-grain" aria-hidden="true"></div><main class="kc-audition-shell">'
            '<header class="kc-topbar">'
            f'<div class="kc-brand"><span class="kc-bath-index" data-kc-index="true">{spec.code}</span><div class="kc-crest-well kc-film-d1">{crest}</div>'
            f'<h1>{get_kinocut_wordmark_svg(15)}<span class="kc-bay-tag">AUDITION BAY</span></h1><span class="kc-badge">{html.escape(loop_badge)}</span></div>'
            f"{inspector}</header>"
            '<div class="kc-stage-wrap"><div class="kc-bezel kc-stage-bezel">'
            f'<div id="videoWell" class="kc-video-well"><video muted playsinline preload="metadata" src="{html.escape(picture)}"></video>'
            '<div class="kc-film-rail rail-l" aria-hidden="true"><span class="kc-rail-edge" data-kc-edge-code="true">BAY 02 · KYANITE BASALT ◆ 24FPS</span></div>'
            '<div class="kc-film-rail rail-r" aria-hidden="true"><span class="kc-rail-edge">24 FPS · 35MM ◆ 24A</span></div>'
            '<div class="kc-gate-optics" aria-hidden="true"><svg class="kc-gate-reticle-svg" viewBox="0 0 740 400" fill="none" preserveAspectRatio="xMidYMid meet" aria-hidden="true"><path d="M18.5 42V10h32M689.5 10h32v32M18.5 358v32h32M689.5 390h32v-32" fill="none" stroke="currentColor" stroke-opacity=".62" stroke-width="1.5" stroke-linecap="square"/></svg><span class="kc-gate-hud" id="audGateHud">GATE 1.85:1 · 180° · FRM 0000 / 0000</span></div>'
            '<div class="kc-transport-dock kc-film kc-film-d3" aria-label="Audition transport">'
            '<button id="playPause" type="button" class="kc-primary kc-icon-btn" title="Play or pause (Space)">Play</button>'
            '<div class="kc-scrub-wrap"><input id="auditionScrub" class="kc-range" type="range" min="0" max="100" step="0.02" value="0" aria-label="Playback scrubber"></div>'
            '<span id="auditionTc" class="kc-tc kc-film-d1">00:00:00:00</span>'
            '<button id="muteBtn" type="button" class="kc-icon-btn" aria-pressed="false" title="Mute or unmute (M)">Mute</button>'
            "</div></div></div></div>"
            '<section class="kc-deck-card kc-film kc-film-d2" aria-label="Audio mixes">'
            '<div class="kc-deck-head"><p class="kc-deck-title">Audio mix stems</p>'
            '<div class="kc-controls"><button id="enable" type="button">Enable audio and play</button>'
            f'<select hidden aria-hidden="true" tabindex="-1">{options}</select>'
            '<label><input id="loop" type="checkbox"> Loop</label>'
            '<p id="status" role="status" hidden></p></div></div>'
            f"{_build_track_console_html(entries)}</section></main>"
            '<footer class="kc-bottom-rail kc-film kc-film-d3" aria-label="Audition telemetry">'
            '<div class="kc-rail-group"><span id="railLed" class="kc-led" aria-hidden="true"></span>'
            f'<span id="railFormula" class="kc-rail-strong">{html.escape(spec.chemistry_formula)}</span>'
            f'<span>·</span><span>Active <strong id="railMix" class="kc-rail-strong">{first_mix}</strong></span></div>'
            f'<div class="kc-rail-group"><span>Density <strong id="railDensity" class="kc-rail-strong">{round(pres * 100)}%</strong></span>'
            f"<span>·</span><span>{html.escape(loop_badge)}</span></div></footer>"
            f'<script id="loop-range" type="application/json">{json.dumps(loop)}</script>\n'
        )
        for track in tracks:
            _write_encoded_track(page, track)
        page.write(f"<script>{player_js}</script></body></html>\n")


_IMAGE_FORMATS = frozenset({"image2", "image2pipe", "ico", "mjpeg", "webp", "gif", "apng", "fits"})


def _is_still_image_format(probe: dict) -> bool:
    fmt = str(probe.get("format", {}).get("format_name") or "").lower()
    tokens = {tok.strip() for tok in fmt.split(",") if tok.strip()}
    return not tokens or any(tok in _IMAGE_FORMATS or tok.endswith("_pipe") for tok in tokens)


def _picture_stream_info(video: Path) -> tuple[int, str]:
    try:
        if not stat.S_ISREG(video.lstat().st_mode):
            raise MCPVideoError("Picture must be a non-symlink regular file", code="invalid_picture")
    except OSError:
        raise MCPVideoError("Picture must be a non-symlink regular file", code="invalid_picture") from None
    try:
        probe = _run_ffprobe_json(str(video))
    except ProcessingError:
        probe = {}
    if _is_still_image_format(probe):
        raise MCPVideoError("Picture must contain a video stream, not a still image", code="invalid_picture")
    streams = probe.get("streams", [])
    for stream in streams:
        if (
            stream.get("codec_type") == "video"
            and not stream.get("disposition", {}).get("attached_pic")
            and stream.get("width", 0) > 0
            and stream.get("height", 0) > 0
        ):
            return stream["index"], str(stream.get("codec_name") or "")
    raise MCPVideoError("Picture must contain a video stream", code="invalid_picture")


def _picture_stream(video: Path) -> int:
    return _picture_stream_info(video)[0]


def _render_wavs(entries: list[dict], tracks: list[Path]) -> list[tuple[str, int]]:
    for entry, audio in zip(entries, tracks, strict=True):
        _run_ffmpeg(
            [
                "-nostdin",
                "-v",
                "error",
                "-i",
                entry["source"],
                "-map",
                "0:a:0",
                "-map_metadata",
                "-1",
                "-af",
                _volume(entry),
                "-c:a",
                "pcm_s16le",
                str(audio),
            ]
        )
    return [(str(track), 0) for track in tracks]


def _review(
    video: Path,
    picture_stream: int,
    entries: list[dict],
    sources: list[_AudioLevels],
    output: Path,
    receipt: dict,
    loop: list[float | None],
    *,
    explicit: bool,
) -> None:
    from ..multipliers.review_ui import _live_src_for_bay

    with anchored_tree(output) as stage:
        picture = f"picture{video.suffix.lower()}"
        _run_ffmpeg(
            [
                "-nostdin",
                "-v",
                "error",
                "-i",
                str(video),
                "-map",
                f"0:{picture_stream}",
                "-c:v",
                "copy",
                "-an",
                "-map_metadata",
                "-1",
                "-map_chapters",
                "-1",
                str(stage / picture),
            ]
        )
        tracks = [stage / f"mix-{index:03}.wav" for index in range(1, len(entries) + 1)]
        _render_matched(lambda: _render_wavs(entries, tracks), entries, sources, receipt, explicit=explicit)
        _write_page(stage / "index.html", picture, entries, tracks, loop, live_src=_live_src_for_bay(output))
        (stage / "receipt.json").write_text(json.dumps(receipt, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def build_ab_audition(
    video_path,
    mixes,
    output_path,
    *,
    mode="multi_audio",
    loudness_match=True,
    target_lufs: float | None = None,
    blind=False,
    loop_start_s: float | None = None,
    loop_end_s: float | None = None,
):
    """Package premixed, picture-aligned audio alternatives and return an audition receipt."""
    video, output = Path(video_path).absolute(), Path(output_path).absolute()
    target = -16.0 if target_lufs is None else target_lufs
    if mode not in ("multi_audio", "review_page") or not math.isfinite(target) or not -70 <= target <= 0:
        raise MCPVideoError("Invalid audition mode or loudness target", code="invalid_parameter")
    if mode == "multi_audio" and output.suffix.lower() not in (".mp4", ".mkv"):
        raise MCPVideoError("Multi-audio audition output must be MP4 or MKV", code="invalid_parameter")
    loop = [loop_start_s, loop_end_s]
    if (loop_start_s is not None or loop_end_s is not None) and (
        loop_start_s is None
        or loop_end_s is None
        or _nonnegative(loop_start_s, "loop_start_s") >= _nonnegative(loop_end_s, "loop_end_s")
    ):
        raise MCPVideoError("Supply an increasing loop start and end in seconds", code="invalid_parameter")
    picture_stream, video_codec = _picture_stream_info(video)
    record_operation_input(str(video))
    entries, sources = _mix_receipts(mixes, blind=blind)
    receipt = {
        "mode": mode,
        "output_path": str(output),
        "video_source": str(video),
        "mixes": entries,
        "loudness_match": loudness_match,
        "target_lufs": target,
        "effective_target_lufs": None,
        "effective_target_rms_dbfs": None,
        "matching_measurement": None,
        "headroom_limited": False,
        "sample_peak_ceiling_dbfs": _SAMPLE_PEAK_CEILING,
        "blind_key": {entry["display_label"]: entry["label"] for entry in entries} if blind else {},
        "loop_start_s": loop_start_s,
        "loop_end_s": loop_end_s,
    }
    explicit = target_lufs is not None
    if mode == "multi_audio":
        with atomic_output(str(output)) as stage:
            _render_matched(
                lambda: _mux(
                    video,
                    entries,
                    stage,
                    picture_stream=picture_stream,
                    video_codec=video_codec,
                    output_suffix=output.suffix.lower(),
                ),
                entries,
                sources,
                receipt,
                explicit=explicit,
            )
    else:
        _review(video, picture_stream, entries, sources, output, receipt, loop, explicit=explicit)
    return receipt
