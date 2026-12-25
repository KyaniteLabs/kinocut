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


_AUDITION_CSS = """
[data-kc-theme="silver-halide"][data-kc-mode="dark"]{--kc-bg-void:#070a0e;--kc-depth-tint-rgb:13 20 28;--kc-depth-tint-rgb-2:10 16 23;--kc-text:#f2f6fa;--kc-muted:#ccd6e2;--kc-dim:#aab8c8;--kc-accent:#b8dced;--kc-accent-rgb:184 220 237;--kc-action:#162834;--kc-action-ink:#f2f6fa;--kc-line:rgba(184,220,237,.16);--kc-line-strong:rgba(184,220,237,.30);--kc-plate-base:#070a0e;--kc-plate-cones:radial-gradient(ellipse 72% 48% at 16% 12%,rgba(120,194,228,.26),transparent 62%),radial-gradient(ellipse 64% 46% at 86% 80%,rgba(184,220,237,.18),transparent 60%),linear-gradient(128deg,transparent 14%,rgba(114,178,214,.14) 42%,rgba(212,236,250,.11) 52%,transparent 80%)}
[data-kc-theme="silver-halide"][data-kc-mode="light"]{--kc-bg-void:#f2f5f8;--kc-depth-tint-rgb:247 249 251;--kc-depth-tint-rgb-2:237 242 246;--kc-text:#0b1016;--kc-muted:#24313f;--kc-dim:#3c4b5c;--kc-accent:#164e63;--kc-accent-rgb:22 78 99;--kc-action:#164e63;--kc-action-ink:#f4f8fa;--kc-line:rgba(22,78,99,.16);--kc-line-strong:rgba(22,78,99,.30);--kc-plate-base:#f2f5f8;--kc-plate-cones:radial-gradient(ellipse 72% 48% at 16% 12%,rgba(112,184,214,.28),transparent 62%),radial-gradient(ellipse 64% 46% at 86% 80%,rgba(166,206,224,.30),transparent 60%)}
[data-kc-theme="ecn2-bath"][data-kc-mode="dark"]{--kc-bg-void:#07090e;--kc-depth-tint-rgb:13 17 26;--kc-depth-tint-rgb-2:10 13 21;--kc-text:#f4f6fa;--kc-muted:#cdd5e2;--kc-dim:#abb5c6;--kc-accent:#e5cfa0;--kc-accent-rgb:229 207 160;--kc-action:#1b2630;--kc-action-ink:#f4f6fa;--kc-line:rgba(229,207,160,.16);--kc-line-strong:rgba(229,207,160,.30);--kc-plate-base:#07090e;--kc-plate-cones:radial-gradient(ellipse 72% 48% at 16% 14%,rgba(72,202,208,.26),transparent 60%),radial-gradient(ellipse 64% 46% at 86% 78%,rgba(112,92,218,.22),transparent 60%),linear-gradient(146deg,transparent 10%,rgba(94,200,200,.18) 38%,rgba(124,96,224,.14) 52%,rgba(229,207,160,.14) 64%,transparent 84%)}
[data-kc-theme="ecn2-bath"][data-kc-mode="light"]{--kc-bg-void:#f5f6f4;--kc-depth-tint-rgb:250 251 249;--kc-depth-tint-rgb-2:238 240 237;--kc-text:#0c1015;--kc-muted:#26303b;--kc-dim:#3f4a57;--kc-accent:#154f57;--kc-accent-rgb:21 79 87;--kc-action:#154f57;--kc-action-ink:#f7faf9;--kc-line:rgba(21,79,87,.16);--kc-line-strong:rgba(21,79,87,.30);--kc-plate-base:#f5f6f4;--kc-plate-cones:radial-gradient(ellipse 72% 48% at 16% 14%,rgba(84,182,188,.24),transparent 60%),radial-gradient(ellipse 64% 46% at 86% 78%,rgba(126,120,198,.16),transparent 60%)}
[data-kc-theme="safelight-fixer"][data-kc-mode="dark"]{--kc-bg-void:#06070a;--kc-depth-tint-rgb:14 16 22;--kc-depth-tint-rgb-2:10 11 16;--kc-text:#f4f5f8;--kc-muted:#cfd3dc;--kc-dim:#adb3c0;--kc-accent:#e6485e;--kc-accent-rgb:230 72 94;--kc-action:#261217;--kc-action-ink:#f8f2f3;--kc-line:rgba(230,72,94,.18);--kc-line-strong:rgba(230,72,94,.34);--kc-plate-base:#06070a;--kc-plate-cones:radial-gradient(ellipse 72% 50% at 86% 12%,rgba(230,56,84,.28),transparent 60%),radial-gradient(ellipse 64% 46% at 14% 84%,rgba(72,178,196,.20),transparent 60%),linear-gradient(124deg,transparent 14%,rgba(230,72,94,.16) 40%,rgba(90,180,196,.14) 56%,transparent 80%)}
[data-kc-theme="safelight-fixer"][data-kc-mode="light"]{--kc-bg-void:#f5f5f7;--kc-depth-tint-rgb:250 250 253;--kc-depth-tint-rgb-2:237 237 241;--kc-text:#0c0b10;--kc-muted:#2a2833;--kc-dim:#43404f;--kc-accent:#991b32;--kc-accent-rgb:153 27 50;--kc-action:#991b32;--kc-action-ink:#faf5f6;--kc-line:rgba(153,27,50,.16);--kc-line-strong:rgba(153,27,50,.30);--kc-plate-base:#f5f5f7;--kc-plate-cones:radial-gradient(ellipse 72% 50% at 86% 12%,rgba(196,56,82,.22),transparent 60%),radial-gradient(ellipse 64% 46% at 14% 84%,rgba(38,108,122,.18),transparent 60%)}
*{box-sizing:border-box} html,body{max-width:100%;overflow-x:hidden}
body{margin:0;padding:.55rem 1rem 2.35rem;min-height:100vh;background-color:var(--kc-bg-void);color:var(--kc-text);font:.88rem/1.42 var(--kc-font-body)}
.kc-bezel{background:transparent!important;padding:3px!important;border-radius:calc(var(--kc-radius) + 3px);box-shadow:0 16px 40px rgba(0,0,0,.38),inset 0 0 0 1px var(--kc-line)!important}
.kc-film,.kc-film-d2,.kc-film-surface{--kc-depth-alpha:clamp(.16,calc(.14 + .20 * var(--kc-presence)),.44);background:linear-gradient(180deg,rgb(var(--kc-depth-tint-rgb)/var(--kc-depth-alpha)),rgb(var(--kc-depth-tint-rgb-2)/max(.12,calc(var(--kc-depth-alpha) - .04))))!important;backdrop-filter:blur(18px) saturate(172%)!important;-webkit-backdrop-filter:blur(18px) saturate(172%)!important;box-shadow:inset 0 1px 0 rgba(255,255,255,.20),inset 0 -1px 0 rgba(0,0,0,.36)!important}
.kc-film-d1{--kc-depth-alpha:clamp(.10,calc(.08 + .14 * var(--kc-presence)),.28);background:rgb(var(--kc-depth-tint-rgb-2)/var(--kc-depth-alpha))!important;backdrop-filter:blur(12px) saturate(160%)!important;-webkit-backdrop-filter:blur(12px) saturate(160%)!important}
.kc-film-d3{--kc-depth-alpha:clamp(.20,calc(.18 + .24 * var(--kc-presence)),.52);background:linear-gradient(180deg,rgb(var(--kc-depth-tint-rgb)/var(--kc-depth-alpha)),rgb(var(--kc-depth-tint-rgb-2)/max(.16,calc(var(--kc-depth-alpha) - .04))))!important;backdrop-filter:blur(22px) saturate(178%)!important;-webkit-backdrop-filter:blur(22px) saturate(178%)!important}
.kc-audition-shell{position:relative;z-index:2;max-width:1240px;margin:0 auto;display:flex;flex-direction:column;gap:.55rem;min-width:0}
.kc-topbar-bezel{z-index:30} .kc-topbar{height:44px;padding:0 .75rem;display:flex;align-items:center;justify-content:space-between;gap:.65rem;overflow:visible}
.kc-brand{display:flex;align-items:center;gap:.55rem;min-width:0} .kc-crest-well{width:28px;height:28px;flex:0 0 28px;display:grid;place-items:center;border-radius:var(--kc-radius-sm);color:var(--kc-accent);box-shadow:inset 0 1px 0 rgba(255,255,255,.18),inset 0 0 0 1px var(--kc-line)}
h1{margin:0;font:600 .86rem/1 var(--kc-font-mono);letter-spacing:.12em;text-transform:uppercase;white-space:nowrap} .kc-badge{font:.68rem/1.15 var(--kc-font-mono);padding:.2rem .46rem;border-radius:var(--kc-radius-sm);color:var(--kc-muted);box-shadow:inset 0 0 0 1px var(--kc-line);font-variant-numeric:tabular-nums;white-space:nowrap}
.kc-stage-wrap{position:relative;width:100%} .kc-stage-wrap::before{content:"";position:absolute;inset:-12px 4% -8px;z-index:0;pointer-events:none;border-radius:26px;background:radial-gradient(ellipse 68% 58% at 50% 48%,rgba(var(--kc-accent-rgb),.18),transparent 72%);filter:blur(24px);opacity:calc(.35 + .55 * var(--kc-halation))}
.kc-stage-card{position:relative;z-index:1;padding:.2rem;min-width:0} .kc-video-well{border-radius:var(--kc-radius);overflow:hidden;background:#040609;box-shadow:inset 0 0 0 1px rgba(255,255,255,.08)}
video{display:block;width:100%;max-height:490px;aspect-ratio:16/9;object-fit:contain;background:#040609}
.kc-console-card{padding:.48rem .7rem;display:flex;flex-wrap:wrap;align-items:center;gap:.5rem;min-width:0}
.kc-console-grid{display:flex;flex-wrap:wrap;align-items:center;gap:.4rem;flex:1 1 auto;min-width:0}
.kc-track-btn{display:inline-flex;align-items:center;gap:.45rem;min-height:34px;padding:.28rem .65rem;border:1px solid var(--kc-line);border-radius:var(--kc-radius-sm);color:var(--kc-text);background:rgb(var(--kc-depth-tint-rgb-2)/.24);backdrop-filter:blur(12px) saturate(160%);-webkit-backdrop-filter:blur(12px) saturate(160%);box-shadow:inset 0 1px 0 rgba(255,255,255,.16);cursor:pointer;transition:border-color 150ms var(--kc-ease-out),background 150ms var(--kc-ease-out)}
.kc-track-btn:hover{border-color:var(--kc-accent);background:rgba(var(--kc-accent-rgb),.12)} .kc-track-btn[aria-pressed="true"]{border-color:var(--kc-accent);background:linear-gradient(180deg,rgba(var(--kc-accent-rgb),.22),rgba(var(--kc-accent-rgb),.09));box-shadow:inset 0 1px 0 rgba(255,255,255,.24),0 0 12px rgba(var(--kc-accent-rgb),.14)}
.kc-track-name{font:600 .78rem/1 var(--kc-font-body);white-space:nowrap} .kc-track-sub{font:.62rem/1 var(--kc-font-mono);color:var(--kc-dim);text-transform:uppercase;white-space:nowrap}
.kc-led{width:5px;height:5px;flex:0 0 5px;border-radius:50%;background:var(--kc-dim);transition:background 180ms var(--kc-ease-out),box-shadow 180ms var(--kc-ease-out)} .kc-led.is-live{background:var(--kc-accent);box-shadow:0 0 7px var(--kc-accent)}
.kc-controls{display:inline-flex;flex-wrap:wrap;gap:.45rem;align-items:center} label{display:inline-flex;align-items:center;gap:.35rem;font:.72rem var(--kc-font-mono);color:var(--kc-muted);min-height:32px}
select,button{min-height:34px;font:500 .78rem var(--kc-font-body);padding:.28rem .65rem;border-radius:var(--kc-radius-sm);border:1px solid var(--kc-line-strong);background:rgb(var(--kc-depth-tint-rgb)/.26);color:var(--kc-text);cursor:pointer;backdrop-filter:blur(14px) saturate(160%);-webkit-backdrop-filter:blur(14px) saturate(160%);box-shadow:inset 0 1px 0 rgba(255,255,255,.18)}
button#enable{border-color:var(--kc-accent);background:linear-gradient(180deg,rgba(var(--kc-accent-rgb),.24),rgba(var(--kc-accent-rgb),.10));color:var(--kc-text);font-weight:600;box-shadow:inset 0 1px 0 rgba(255,255,255,.26),0 0 14px rgba(var(--kc-accent-rgb),.16)}
button#enable:hover{background:linear-gradient(180deg,rgba(var(--kc-accent-rgb),.32),rgba(var(--kc-accent-rgb),.16))} button:focus-visible,select:focus-visible,input:focus-visible{outline:2px solid var(--kc-accent);outline-offset:2px}
#status{margin:0 0 0 auto;font:.7rem var(--kc-font-mono);color:var(--kc-muted);white-space:nowrap;overflow:hidden;text-overflow:ellipsis;max-width:280px}
.kc-inspector-trigger{min-height:30px;padding:.22rem .55rem;background:rgb(var(--kc-depth-tint-rgb-2)/.28);border:1px solid var(--kc-line-strong);font:.72rem var(--kc-font-mono)}
.kc-bottom-rail{position:fixed;left:0;right:0;bottom:0;z-index:25;height:28px;padding:0 1rem;border-top:1px solid var(--kc-line-strong);display:flex;align-items:center;justify-content:space-between;gap:.6rem;font:.66rem/1 var(--kc-font-mono);font-variant-numeric:tabular-nums;color:var(--kc-muted)}
.kc-rail-group{display:inline-flex;align-items:center;gap:.45rem;white-space:nowrap} .kc-rail-strong{color:var(--kc-text);font-weight:600}
[data-kc-solid="true"] .kc-bezel{background:var(--kc-surface-1)!important;box-shadow:0 0 0 1px var(--kc-line-strong)!important} [data-kc-solid="true"] .kc-led.is-live{box-shadow:none!important}
@media (max-width:600px){body{padding:.45rem .45rem 3.4rem}.kc-topbar{height:auto;padding:.45rem .6rem;flex-wrap:wrap}.kc-console-card{flex-direction:column;align-items:stretch}#status{margin-left:0;max-width:none}.kc-bottom-rail{height:auto;padding:.35rem .55rem;flex-wrap:wrap;font-size:.62rem}}
@media (prefers-reduced-transparency:reduce){.kc-bottom-rail,.kc-film,.kc-film-d1,.kc-film-d2,.kc-film-d3{background:Canvas!important;color:CanvasText!important;border-color:CanvasText}} @media (forced-colors:active){.kc-led.is-live{box-shadow:none!important;border:1px solid CanvasText}.kc-track-btn,.kc-badge{border:1px solid CanvasText;box-shadow:none}}
""".strip()

_PLAYER = """
const picture = document.querySelector('video'); const picker = document.querySelector('select'); const enable = document.querySelector('#enable'); const loop = document.querySelector('#loop');
const status = document.querySelector('#status'); const [loopStart, loopEnd] = JSON.parse(document.querySelector('#loop-range').textContent); const tracks = [...document.querySelectorAll('.track')];
let context, buffers, gains, voices = [], anchor, flowing = false; function syncDeckUi() { if (typeof document.getElementById !== 'function') return;
const idx = picker ? (picker.selectedIndex || 0) : 0; const rMix = document.getElementById('railMix');
if (rMix && picker && picker.options && picker.options[idx]) rMix.textContent = picker.options[idx].textContent; const rLed = document.getElementById('railLed');
if (rLed && rLed.classList) rLed.classList.toggle('is-live', flowing); const cards = typeof document.querySelectorAll === 'function' ? [...document.querySelectorAll('.kc-track-btn')] : [];
cards.forEach((card, i) => { const active = i === idx; if (card && card.setAttribute) card.setAttribute('aria-pressed', active ? 'true' : 'false');
const led = card && card.querySelector ? card.querySelector('.kc-led') : null; if (led && led.classList) led.classList.toggle('is-live', active && flowing); }); const root = document.documentElement;
const sys = (root && root.dataset && root.dataset.kcTheme) || 'safelight-fixer'; const rf = document.getElementById('railFormula');
const map = {'silver-halide':'AgBr · Gelatin-Silver · Na₂SeO₃','ecn2-bath':'500T · Dichroic · Champagne / Cyan','safelight-fixer':'650nm Ortho · Thiosulfate Quartz'}; if (rf && map[sys]) rf.textContent = map[sys];
const rd = document.getElementById('railDensity'); const pSl = document.getElementById('kcPresenceSlider'); if (rd && pSl) rd.textContent = Math.round(Number(pSl.value || 0.68) * 100) + '%'; }
function selectMix() { gains?.forEach((bus, index) => bus.gain.setValueAtTime(Number(index === picker.selectedIndex), context.currentTime)); syncDeckUi(); } function stopVoices() {
voices.forEach(voice => { voice.stop(); voice.disconnect(); }); voices = []; anchor = undefined; } function startVoices() { stopVoices(); const rate = picture.playbackRate;
if (!buffers || !flowing || picture.paused || picture.seeking || rate <= 0) return; const when = context.currentTime + 0.01; const mediaTime = picture.currentTime + 0.01 * rate;
anchor = {when, mediaTime, rate}; buffers.forEach((buffer, index) => { if (mediaTime >= buffer.duration) return; const voice = context.createBufferSource(); voice.buffer = buffer;
voice.playbackRate.value = rate; voice.connect(gains[index]); voice.start(when, mediaTime); voices.push(voice); }); } function tick() { if (flowing && !picture.paused && !picture.seeking) {
if (loop.checked && (picture.currentTime >= loopEnd || picture.currentTime < loopStart)) { picture.currentTime = loopStart; } else if (anchor) {
const expected = anchor.mediaTime + (context.currentTime - anchor.when) * anchor.rate; if (Math.abs(expected - picture.currentTime) > 0.025) startVoices(); } } requestAnimationFrame(tick); }
enable.addEventListener('click', async () => { enable.disabled = true; status.textContent = 'Loading mixes…'; try { context ??= new AudioContext(); await context.resume();
buffers ??= await Promise.all(tracks.map(track => { const payload = track.textContent.replace(/^data:[^;]+;base64,/, '');
const bytes = Uint8Array.from(atob(payload), character => character.charCodeAt(0)); return context.decodeAudioData(bytes.buffer); })); gains ??= buffers.map(() => { const bus = context.createGain();
bus.connect(context.destination); return bus; }); selectMix(); if (picture.paused) await picture.play(); else startVoices(); status.textContent = 'Ready'; enable.hidden = true; } catch (error) {
status.textContent = 'Could not start audition audio: ' + error.message; enable.disabled = false; } }); picker.addEventListener('change', selectMix);
picture.addEventListener('playing', () => { flowing = true; startVoices(); syncDeckUi(); }); for (const name of ['waiting', 'pause']) {
picture.addEventListener(name, () => { flowing = false; stopVoices(); syncDeckUi(); }); } picture.addEventListener('ended', () => { flowing = false; stopVoices(); syncDeckUi();
if (loop.checked && loopStart < picture.duration) { picture.currentTime = loopStart; picture.play().catch(error => { status.textContent = error.message; }); } });
picture.addEventListener('seeking', stopVoices); for (const name of ['seeked', 'ratechange']) picture.addEventListener(name, startVoices); if (loopStart === null) { loop.disabled = true;
loop.parentElement.hidden = true; } if (typeof document.getElementById === 'function' && typeof document.querySelectorAll === 'function') {
[...document.querySelectorAll('.kc-track-btn')].forEach((btn, i) => { if (btn && btn.addEventListener) btn.addEventListener('click', () => { if (picker) picker.selectedIndex = i; selectMix(); }); });
if (typeof document.addEventListener === 'function') { document.addEventListener('click', syncDeckUi); document.addEventListener('input', syncDeckUi); } syncDeckUi(); } requestAnimationFrame(tick);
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
    cards = []
    for idx, entry in enumerate(entries):
        label = html.escape(entry["display_label"])
        pressed = "true" if idx == 0 else "false"
        cards.append(
            f'<button type="button" class="kc-track-btn" aria-pressed="{pressed}">'
            '<span class="kc-led" aria-hidden="true"></span>'
            f'<span class="kc-track-name">{label}</span>'
            f'<span class="kc-track-sub">Bus {idx + 1:02d}</span></button>'
        )
    return f'<div class="kc-console-grid" role="group" aria-label="Audio mix consoles">{"".join(cards)}</div>'


def _write_page(path: Path, picture: str, entries: list[dict], tracks: list[Path], loop: list) -> None:
    resolved = resolve_active_theme()
    sys_id = resolved["system"]
    pol = resolved["resolved_polarity"]
    spec = resolved["spec"]
    pres = float(resolved["presence"])
    hala = float(resolved["halation"])
    solid = bool(resolved["solid"])
    solid_attr = ' data-kc-solid="true"' if solid else ""
    inspector = build_bath_inspector_html(
        active_system=sys_id, active_polarity=pol, presence=pres, halation=hala, solid=solid
    )
    crest = get_lab_crest_svg(sys_id, 18)
    first_mix = html.escape(entries[0]["display_label"]) if entries else "None"
    loop_badge = f"Loop {loop[0]:.2f}s-{loop[1]:.2f}s" if loop[0] is not None and loop[1] is not None else "Full cut"
    player_js = _PLAYER.replace("__BATH_INSPECTOR_JS__", build_bath_inspector_js())
    with path.open("w", encoding="utf-8") as page:
        page.write(
            f'<!doctype html><html lang="en" data-kc-theme="{sys_id}" data-kc-mode="{pol}"{solid_attr}>'
            '<head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">'
            f"<title>Mix audition</title><style>\n{build_all_states_css()}\n{_AUDITION_CSS}\n</style></head>"
            '<body class="kc-weave"><div class="kc-darkroom-plate" aria-hidden="true"></div>'
            '<div class="kc-film-grain" aria-hidden="true"></div><main class="kc-audition-shell">'
            '<div class="kc-bezel kc-topbar-bezel"><header class="kc-topbar kc-film kc-film-d3 kc-collar">'
            f'<div class="kc-brand"><div class="kc-crest-well kc-film-d1">{crest}</div>'
            f'<h1>KINOCUT · Mix audition</h1><span class="kc-badge">{html.escape(loop_badge)}</span></div>'
            f"{inspector}</header></div>"
            '<div class="kc-stage-wrap"><div class="kc-bezel"><section class="kc-stage-card kc-film kc-film-d2">'
            f'<div class="kc-video-well"><video controls muted playsinline preload="metadata" src="{html.escape(picture)}"></video></div>'
            "</section></div></div>"
            '<div class="kc-bezel"><section class="kc-console-card kc-film kc-film-d3">'
            f"{_build_track_console_html(entries)}"
            '<div class="kc-controls"><button id="enable" type="button">Enable audio and play</button>'
            "<label>Mix <select>"
        )
        for entry in entries:
            page.write(f"<option>{html.escape(entry['display_label'])}</option>")
        page.write(
            '</select></label><label><input id="loop" type="checkbox"> Loop</label></div>'
            '<p id="status" role="status">Standby — enable audio.</p></section></div></main>'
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
        _write_page(stage / "index.html", picture, entries, tracks, loop)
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
