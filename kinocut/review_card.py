"""Self-contained HTML review card for Hermes Desktop chat.

Hermes renders ``::preview{file="card.html"}`` inline in a sandboxed iframe with
an opaque origin, so relative file references do not load: every image is
embedded as a ``data:`` URI, and so is the muted preview player. A ``<button data-hermes-send="text">`` sends
``text`` back as a hidden user turn (Hermes caps it at 500 characters).
"""

from __future__ import annotations

import base64
import contextlib
import html
import os
import tempfile
from typing import Any

from .errors import MCPVideoError
from .film_chemistry_themes import (
    build_brand_fonts_css,
    build_compact_card_style,
    get_kinocut_wordmark_svg,
    get_lab_crest_svg,
    resolve_active_theme,
)
from .hashing import file_sha256 as _sha256_file
from .review_card_facts import _audio_fact, _review_actions, _shot_bytes
from .validation_errors import exception_kind, rejected_value

MAX_SEND_TEXT = 500
MAX_INLINE_IMAGE_BYTES = 200 * 1024
MAX_IMAGE_WIDTH = 960
_ALLOWED_MIME = frozenset({"image/jpeg", "image/png"})
# Hermes web reads at most 512 KB of a previewed text file; stay under it.
MAX_CARD_BYTES = 480 * 1024
SHEET_BYTES_WITH_PLAYER = 60 * 1024
POSTER_WIDTH = 480
MIN_PREVIEW_BITRATE = 48_000
MAX_PREVIEW_BITRATE = 400_000
# A poster darker than this mean luma (0-255) reads as a black frame.
MIN_POSTER_LUMA = 24

_CARD_OPTICS_CSS = (
    "\n:root[data-kc-theme='silver-halide']{--kc-c1:rgba(143,201,210,.16);--kc-c2:rgba(79,214,228,.11);--kc-plate-bg:#06090d}\n:root[data-kc-theme='silver-halide'][data-kc-mode='light']{--kc-c1:rgba(168,228,236,.24);--kc-c2:rgba(214,234,240,.22);--kc-plate-bg:#f2f6f7}\n:root[data-kc-theme='ecn2-bath']{--kc-c1:rgba(79,214,228,.14);--kc-c2:rgba(10,111,173,.16);--kc-plate-bg:#030508}\n:root[data-kc-theme='ecn2-bath'][data-kc-mode='light']{--kc-c1:rgba(126,214,226,.20);--kc-c2:rgba(233,201,96,.16);--kc-plate-bg:#f1f4f6}\n:root[data-kc-theme='safelight-fixer']{--kc-c1:rgba(176,16,58,.28);--kc-c2:rgba(138,12,44,.22);--kc-plate-bg:#080407}\n:root[data-kc-theme='safelight-fixer'][data-kc-mode='light']{--kc-c1:rgba(218,162,178,.22);--kc-c2:rgba(234,218,224,.22);--kc-plate-bg:#f5f1f3}\n.kc-card-plate{position:fixed;inset:0;z-index:0;pointer-events:none;background:radial-gradient(ellipse 76% 54% at 14% 12%,var(--kc-c1),transparent 62%),radial-gradient(ellipse 68% 50% at 86% 82%,var(--kc-c2),transparent 62%),var(--kc-plate-bg,var(--kc-card))}\n.kc-card-bezel{position:relative;z-index:1;max-width:960px;margin:0 auto;padding:0;border-radius:var(--kc-radius)}\n.kc-card-bezel>.card{--cc:var(--card,var(--kc-card));max-width:none;margin:0;padding:12px 14px;border:1px solid var(--kc-line);border-radius:var(--kc-radius);background:color-mix(in srgb,var(--cc) 56%,transparent);backdrop-filter:blur(20px) saturate(168%);-webkit-backdrop-filter:blur(20px) saturate(168%);box-shadow:inset 0 1px 0 color-mix(in srgb,var(--kc-fg) 14%,transparent),0 14px 34px color-mix(in srgb,#000 32%,transparent)}\n[data-kc-mode='light'] .kc-card-bezel>.card{background:color-mix(in srgb,var(--cc) 80%,transparent);box-shadow:inset 0 1px 0 color-mix(in srgb,#fff 75%,transparent),0 10px 26px color-mix(in srgb,#000 10%,transparent)}\n.kc-card-head{display:flex;align-items:center;gap:10px;margin:0 0 10px;padding-bottom:8px;border-bottom:1px solid var(--kc-line)}\n.kc-crest-well{width:28px;height:28px;flex:0 0 28px;display:grid;place-items:center;border-radius:var(--kc-rsm);color:var(--kc-accent);box-shadow:inset 0 0 0 1px var(--kc-line)}\n.kc-card-titlebox{min-width:0;flex:1}.kc-eyebrow{display:flex;align-items:center;gap:6px;font:600 10px/1.2 'JetBrains Mono','SF Mono',ui-monospace,'Menlo','Consolas',monospace;text-transform:uppercase;letter-spacing:.1em;color:var(--kc-amber,var(--kc-accent));margin:0 0 3px}.kc-wordmark{display:block;color:var(--kc-fg)}.kc-card-head h1{margin:0;font:700 16px/1.18 'Space Grotesk','Plus Jakarta Sans',system-ui,sans-serif;letter-spacing:-.015em}\n.kc-card-grid{display:flex;flex-direction:column;gap:10px;margin:0 0 8px}\n@media (min-width:740px){.kc-card-grid.has-both{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));align-items:stretch;gap:12px}.kc-card-right{display:flex;flex-direction:column}}\n.kc-media-well{position:relative;border-radius:var(--kc-rsm);overflow:hidden;background:color-mix(in srgb,var(--cc) 28%,#06070a);box-shadow:inset 0 0 0 1px var(--kc-line);aspect-ratio:16/9}\n.kc-media-well video,.kc-card-right img{display:block;width:100%;height:100%;object-fit:cover;margin:0;border:0;border-radius:var(--kc-rsm);background:#06070a}\nvideo::-webkit-media-controls,video::-webkit-media-controls-enclosure{display:none!important;opacity:0;pointer-events:none}\n"
    ".kc-card-rail{position:absolute;top:0;bottom:0;width:26px;z-index:4;pointer-events:none;display:flex;align-items:center;justify-content:center;background:color-mix(in srgb,var(--kc-plate-bg,#030508) 96%,#000);border-color:color-mix(in srgb,#c8dce6 14%,transparent);border-style:solid;border-width:0}.kc-card-rail::before{content:'';position:absolute;top:5px;bottom:5px;width:11px;background-image:url(\"data:image/svg+xml,%3Csvg xmlns='http:%2F%2Fwww.w3.org%2F2000%2Fsvg' width='11' height='22' fill='none'%3E%3Crect x='2' y='6' width='7' height='10' rx='1.6' fill='%23050608' fill-opacity='.88' stroke='%23ffffff' stroke-opacity='.32' stroke-width='.65'/%3E%3C/svg%3E\");background-repeat:no-repeat space;background-position:center top;opacity:.88}.kc-card-rail.rail-l{left:0;border-right-width:1px}.kc-card-rail.rail-l::before{left:1px}.kc-card-rail.rail-r{right:0;border-left-width:1px}.kc-card-rail.rail-r::before{right:1px}.kc-card-edge{position:relative;z-index:2;writing-mode:vertical-rl;transform:rotate(180deg);font:400 7px/1 'JetBrains Mono','SF Mono',ui-monospace,'Menlo','Consolas',monospace;letter-spacing:.12em;color:color-mix(in srgb,var(--kc-accent) 88%,transparent);white-space:nowrap}.kc-card-rail.rail-l .kc-card-edge{margin-left:11px}.kc-card-rail.rail-r .kc-card-edge{margin-right:11px}[data-kc-mode='light'] .kc-card-rail{background:color-mix(in srgb,#e4edf2 97%,#f2f6f7);border-color:color-mix(in srgb,#1b2d38 24%,transparent)}[data-kc-mode='light'] .kc-card-rail::before{background-image:url(\"data:image/svg+xml,%3Csvg xmlns='http:%2F%2Fwww.w3.org%2F2000%2Fsvg' width='11' height='22' fill='none'%3E%3Crect x='2' y='6' width='7' height='10' rx='1.6' fill='%23eef4f7' fill-opacity='.96' stroke='%231b2d38' stroke-opacity='.42' stroke-width='.65'/%3E%3C/svg%3E\")}\n.kc-card-optics{position:absolute;inset:8px 32px 48px 32px;z-index:4;pointer-events:none;color:var(--kc-accent);display:flex;align-items:center;justify-content:center}.kc-card-reticle{width:100%;height:100%;display:block}\n.kc-card-hud{position:absolute;top:6px;left:50%;transform:translateX(-50%);z-index:4;pointer-events:none;font:400 9.5px/1 'JetBrains Mono','SF Mono',ui-monospace,'Menlo','Consolas',monospace;letter-spacing:.1em;color:var(--kc-fg);background:color-mix(in srgb,#0a0507 58%,transparent);padding:3px 7px;border-radius:5px;box-shadow:inset 0 0 0 1px var(--kc-line);white-space:nowrap}[data-kc-mode='light'] .kc-card-hud{background:color-mix(in srgb,#faf7f1 82%,transparent)}\n.kc-vp-dock{position:absolute;left:26px;right:26px;bottom:0;z-index:5;display:flex;align-items:center;gap:6px;padding:6px 10px;border-radius:0;border-top:1px solid var(--kc-line);background:color-mix(in srgb,#0a0507 40%,transparent);backdrop-filter:blur(8px) saturate(180%);-webkit-backdrop-filter:blur(8px) saturate(180%);box-shadow:inset 0 1px 0 color-mix(in srgb,var(--kc-fg) 22%,transparent)}\n[data-kc-mode='light'] .kc-vp-dock{background:color-mix(in srgb,#faf7f1 72%,transparent)}\n.kc-vp-btn{min-height:32px;min-width:54px;padding:2px 8px;border:1px solid var(--kc-line);border-radius:var(--kc-rsm);background:color-mix(in srgb,var(--kc-accent) 20%,color-mix(in srgb,#0a0507 74%,transparent));color:var(--kc-fg);font:500 11px/1 inherit;cursor:pointer}\n.kc-vp-btn:hover{background:color-mix(in srgb,var(--kc-accent) 26%,color-mix(in srgb,#0a0507 76%,transparent))}\n[data-kc-mode='light'] .kc-vp-btn{background:var(--kc-action);border-color:var(--kc-action);color:#faf8f4}[data-kc-mode='light'] .kc-vp-btn:hover{background:var(--kc-action-hi);border-color:var(--kc-action-hi)}\n.kc-vp-bar{-webkit-appearance:none;appearance:none;flex:1;min-width:60px;height:4px;border-radius:2px;background:rgb(4 5 8/.92);box-shadow:0 0 0 1px rgb(244 245 248/.82);cursor:pointer}.kc-vp-bar::-webkit-slider-thumb{-webkit-appearance:none;appearance:none;width:16px;height:16px;border-radius:50%;background:radial-gradient(circle,var(--kc-accent) 28%,var(--kc-card) 32%);border:1.5px solid var(--kc-accent);cursor:grab}.kc-vp-bar::-moz-range-thumb{width:16px;height:16px;border-radius:50%;background:radial-gradient(circle,var(--kc-accent) 28%,var(--kc-card) 32%);border:1.5px solid var(--kc-accent);cursor:grab}.kc-vp-time{font:400 10.5px/1 'JetBrains Mono','SF Mono',ui-monospace,'Menlo','Consolas',monospace;font-variant-numeric:tabular-nums;-webkit-font-smoothing:antialiased;color:var(--kc-fg);background:color-mix(in srgb,#0a0507 66%,transparent);padding:4px 7px;border-radius:var(--kc-rsm);min-width:128px;text-align:center;white-space:nowrap}\n[data-kc-mode='light'] .kc-vp-time{background:color-mix(in srgb,#faf7f1 84%,transparent)}\ndl{display:grid;gap:6px;margin:8px 0 0;grid-template-columns:repeat(auto-fit,minmax(88px,1fr))}\ndl>div{padding:5px 8px;border-radius:var(--kc-rsm);background:color-mix(in srgb,var(--cc) 38%,transparent);box-shadow:inset 0 0 0 1px var(--kc-line)}\ndt{font:500 10px/1.15 inherit;color:var(--kc-dim);margin-bottom:2px}dd{font:500 11.5px/1.25 inherit;font-variant-numeric:tabular-nums;color:var(--kc-fg)}\n.actions{gap:6px;margin-top:8px}.actions button{min-height:40px;padding:6px 14px;font:500 13px/1.1 inherit;background:color-mix(in srgb,var(--cc) 42%,transparent);color:var(--foreground,var(--kc-fg));border:1px solid var(--kc-line);border-radius:var(--kc-rsm)}\n.actions button:first-child{min-height:42px;font-weight:600;border-color:var(--kc-accent);background:color-mix(in srgb,var(--kc-accent) 20%,transparent)}\n.send-status:empty{display:none}\n[data-kc-solid=\"true\"] .kc-card-plate,[data-kc-solid=\"true\"] .kc-card-rail,[data-kc-solid=\"true\"] .kc-card-optics{display:none!important}\n[data-kc-solid=\"true\"] .kc-vp-dock{left:0!important;right:0!important}\n[data-kc-solid=\"true\"] .kc-card-bezel>.card,[data-kc-solid=\"true\"] .kc-vp-dock,[data-kc-solid=\"true\"] .kc-vp-time,[data-kc-solid=\"true\"] .kc-card-hud{background:var(--kc-card)!important;backdrop-filter:none!important;-webkit-backdrop-filter:none!important}\n@media (prefers-reduced-transparency:reduce){.kc-card-plate,.kc-card-rail,.kc-card-optics{display:none!important}.kc-vp-dock{left:0!important;right:0!important}.kc-card-bezel>.card,[data-kc-mode='light'] .kc-card-bezel>.card,.kc-vp-dock,.kc-vp-time,.kc-card-hud{background:Canvas!important;color:CanvasText!important;backdrop-filter:none!important;-webkit-backdrop-filter:none!important}}\n@media (forced-colors:active){.kc-card-plate,.kc-card-rail,.kc-card-optics{display:none!important}.kc-vp-dock{left:0!important;right:0!important}.kc-card-bezel>.card,[data-kc-mode='light'] .kc-card-bezel>.card,.kc-vp-dock,.kc-vp-time,.kc-card-hud{background:Canvas!important;color:CanvasText!important;border-color:CanvasText!important;backdrop-filter:none!important;-webkit-backdrop-filter:none!important;box-shadow:none!important}.actions button,.kc-vp-btn{background:ButtonFace!important;color:ButtonText!important;border-color:ButtonText!important;box-shadow:none!important}}\n"
    ".kc-card-right.is-shots{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:8px;align-content:start}\n"
    ".kc-card-right.is-shots .kc-media-well{aspect-ratio:16/9}\n"
)

_VP_SCRIPT = (
    "<script>(function(){document.querySelectorAll('.kc-media-well').forEach(function(w){"
    "var v=w.querySelector('video'),b=w.querySelector('.kc-vp-btn'),r=w.querySelector('.kc-vp-bar'),t=w.querySelector('.kc-vp-time');if(!v||!b||!r)return;v.controls=false;var pad=function(n){return String(n).padStart(2,'0');};var fmt=function(s){s=isFinite(s)&&s>0?s:0;var w0=Math.floor(s);return pad(Math.floor(w0/3600))+':'+pad(Math.floor((w0%3600)/60))+':'+pad(w0%60)+':'+pad(Math.floor((s-w0)*24));};var sync=function(){b.textContent=v.paused?'Play':'Pause';if(isFinite(v.duration)&&v.duration>0)r.value=String(v.currentTime/v.duration*100);if(t)t.textContent=fmt(v.currentTime)+(isFinite(v.duration)&&v.duration>0?' / '+fmt(v.duration):'');};b.addEventListener('click',function(){v.paused?v.play():v.pause();});r.addEventListener('input',function(){if(isFinite(v.duration))v.currentTime=v.duration*Number(r.value)/100;});['play','pause','timeupdate','loadedmetadata'].forEach(function(ev){v.addEventListener(ev,sync);});sync();});})();</script>"
)


_CARD_EDGE_CODES = {
    "silver-halide": "BAY 01 · AG · CALCITE ◆ 24FPS",
    "ecn2-bath": "BAY 02 · KYANITE BASALT ◆ 24FPS",
    "safelight-fixer": "BAY 03 · 650NM · GATE ◆ 24FPS",
}


def _render_video_well(video: bytes, poster: bytes | None, title: str, edge_code: str = "") -> str:
    poster_attr = f' poster="data:image/jpeg;base64,{base64.b64encode(poster).decode("ascii")}"' if poster else ""
    left_edge = _esc(edge_code or _CARD_EDGE_CODES["ecn2-bath"])
    return (
        '<div class="kc-media-well">'
        f'<video src="data:video/mp4;base64,{base64.b64encode(video).decode("ascii")}"{poster_attr}'
        f' muted autoplay loop playsinline controls aria-label="Preview of {_esc(title)}"></video>'
        f'<div class="kc-card-rail rail-l" aria-hidden="true"><span class="kc-card-edge">{left_edge}</span></div>'
        '<div class="kc-card-rail rail-r" aria-hidden="true"><span class="kc-card-edge">24 FPS · 35MM ◆ 24A</span></div>'
        '<div class="kc-card-optics" aria-hidden="true"><svg class="kc-card-reticle" viewBox="0 0 640 360" fill="none" preserveAspectRatio="xMidYMid meet" aria-hidden="true"><path d="M16 40V9h30M594 9h30v31M16 320v31h30M594 351h30v-31" fill="none" stroke="currentColor" stroke-opacity=".68" stroke-width="1.6" stroke-linecap="square"/></svg></div>'
        '<span class="kc-card-hud" aria-hidden="true">GATE 16:9 · 24 FPS</span>'
        '<div class="kc-vp-dock"><button type="button" class="kc-vp-btn" aria-label="Play or pause preview">Pause</button>'
        '<input type="range" class="kc-vp-bar" min="0" max="100" step="0.5" value="0" aria-label="Preview timeline">'
        '<span class="kc-vp-time">0:00</span></div></div>'
    )


def _card_style_sheet() -> str:
    return build_compact_card_style() + _CARD_OPTICS_CSS


_STYLE = _card_style_sheet()


def _esc(value: object) -> str:
    return html.escape(str(value), quote=True)


_INTENT_ACK_SCRIPT = (
    "<script>(function(){var h=window.hermes;if(!h||typeof h.send!=='function')return;"
    "var st=document.querySelector('.send-status');var btns=document.querySelectorAll('[data-hermes-send]');"
    "btns.forEach(function(b){var p=b.getAttribute('data-hermes-send')||'';"
    "b.setAttribute('data-kinocut-send',p);b.removeAttribute('data-hermes-send');"
    "b.addEventListener('click',function(){if(b.disabled)return;b.disabled=true;"
    "if(st)st.textContent='Sending\u2026';"
    "Promise.resolve(h.send(p)).then(function(ack){"
    "if(ack&&ack.ok){if(st)st.textContent='Sent \u2713';return;}"
    "b.disabled=false;var err=(ack&&ack.error)||'undelivered';"
    "if(st)st.textContent=err==='too_long'?'Prompt too long':err==='throttled'?'Wait a moment\u2026':'Send failed: '+err;"
    "}).catch(function(){b.disabled=false;if(st)st.textContent='Send failed';});});});})();</script>"
)


def render_review_card(
    *,
    title: str,
    facts: dict[str, str],
    images: list[tuple[str, bytes, str]],
    actions: list[tuple[str, str]],
    video: bytes | None = None,
    poster: bytes | None = None,
    input_sha256: str | None = None,
    shots: list[tuple[str, bytes, str]] | None = None,
) -> str:
    """Return one self-contained HTML document with no external URLs (``shots`` sit beside the player, ``images`` only without it)."""
    resolved = resolve_active_theme()
    spec = resolved["spec"]
    crest_svg = get_lab_crest_svg(resolved["system"], 18)
    card_attrs = f' class="card" data-input-sha256="{_esc(input_sha256)}"' if input_sha256 else ' class="card"'
    parts = [
        "<!doctype html>",
        f'<html lang="en" data-kc-theme="{resolved["system"]}" data-kc-mode="{resolved["resolved_polarity"]}" data-kc-solid="{"true" if resolved["solid"] else "false"}"><head><meta charset="utf-8">',
        '<meta name="viewport" content="width=device-width,initial-scale=1">',
    ]
    if input_sha256:
        parts.append(f'<meta name="kinocut-input-sha256" content="{_esc(input_sha256)}">')
    parts.extend(
        [
            f"<title>{_esc(title)}</title><style>{_card_style_sheet()}</style></head><body>",
            '<div class="kc-card-plate" aria-hidden="true"></div><div class="kc-card-bezel">',
            f'<div{card_attrs}><div class="kc-card-head"><div class="kc-crest-well">{crest_svg}</div>',
            f'<div class="kc-card-titlebox"><p class="kc-eyebrow">{get_kinocut_wordmark_svg(11)}<span>VIDEO RECEIPT · {_esc(spec.code)} {_esc(spec.short_label)}</span></p>',
            f"<h1>{_esc(title)}</h1></div></div>",
        ]
    )
    beside_player = shots if (video and shots) else images
    grid_cls = "kc-card-grid has-both" if (video and beside_player) else "kc-card-grid"
    parts.append(f'<div class="{grid_cls}">')
    if video:
        edge_code = _CARD_EDGE_CODES.get(resolved["system"], _CARD_EDGE_CODES["ecn2-bath"])
        parts.append('<div class="kc-card-left">' + _render_video_well(video, poster, title, edge_code) + "</div>")
    if beside_player:
        parts.append('<div class="kc-card-right is-shots">' if (video and shots) else '<div class="kc-card-right">')
        for alt, data, mime in beside_player:
            if mime not in _ALLOWED_MIME:
                raise MCPVideoError(
                    f"Unsupported image type for review card: {rejected_value(mime)}",
                    error_type="validation_error",
                    code="invalid_parameter",
                )
            encoded = base64.b64encode(data).decode("ascii")
            parts.append(f'<div class="kc-media-well"><img src="data:{mime};base64,{encoded}" alt="{_esc(alt)}"></div>')
        parts.append("</div>")
    parts.append("</div>")
    if facts:
        parts.append(
            "<dl>" + "".join(f"<div><dt>{_esc(k)}</dt><dd>{_esc(v)}</dd></div>" for k, v in facts.items()) + "</dl>"
        )
    if actions:
        btns = "".join(
            f'<button type="button" data-hermes-send="{_esc(s[:MAX_SEND_TEXT])}">{_esc(lbl)}</button>'
            for lbl, s in actions
        )
        parts.append(
            f'<div class="actions">{btns}</div><div class="send-status" role="status" aria-live="polite"></div>{_INTENT_ACK_SCRIPT}'
        )
    if video:
        parts.append(_VP_SCRIPT)
    parts.append("</div></div></body></html>")
    doc = "\n".join(parts) + "\n"
    fonts = build_brand_fonts_css()
    if fonts and len(doc.encode("utf-8")) + len(fonts.encode("utf-8")) <= MAX_CARD_BYTES:
        doc = doc.replace("<style>", f"<style>{fonts}", 1)
    return doc


def _jpeg(image_path: str, width: int, qscale: int) -> bytes:
    """Encode one image as JPEG no wider than ``width`` with FFmpeg (``qscale``: 2 best .. 31 worst)."""
    from .ffmpeg_helpers import _run_ffmpeg_bytes

    # FFmpeg is a core dependency; Pillow is not, so a plain install can still build the card.
    return _run_ffmpeg_bytes(
        [
            "-v", "error", "-i", image_path, "-frames:v", "1",
            "-vf", f"scale=w='min({width},iw)':h=-2,format=yuvj420p",
            "-q:v", str(qscale), "-f", "image2pipe", "-c:v", "mjpeg", "pipe:1",
        ]
    )  # fmt: skip


def _mean_luma(image_path: str) -> float:
    """Mean 8-bit luma of an image, sampled on a 16x16 grayscale thumbnail."""
    try:
        from PIL import Image  # type: ignore[import-untyped]
    except ImportError:
        Image = None  # type: ignore[assignment]
    if Image is not None:
        try:
            with Image.open(image_path) as img:
                thumb = img.convert("L").resize((16, 16))
                raw = thumb.tobytes()
            return sum(raw) / len(raw) if raw else 0.0
        except OSError:
            pass

    from .ffmpeg_helpers import _run_ffmpeg_bytes

    raw = _run_ffmpeg_bytes(
        [
            "-v", "error", "-i", image_path, "-frames:v", "1",
            "-vf", "scale=16:16,format=gray", "-f", "rawvideo", "pipe:1",
        ]
    )  # fmt: skip
    return sum(raw) / len(raw) if raw else 0.0


def _sheet_bytes(sheet_path: str, max_bytes: int = MAX_INLINE_IMAGE_BYTES) -> tuple[bytes, str]:
    """Return the contact sheet bytes, downscaled to JPEG when over ``max_bytes``."""
    with open(sheet_path, "rb") as fh:
        raw = fh.read()
    mime = "image/png" if raw[:8] == b"\x89PNG\r\n\x1a\n" else "image/jpeg"
    if len(raw) <= max_bytes:
        return raw, mime
    data = _jpeg(sheet_path, MAX_IMAGE_WIDTH, 5)
    for width, qscale in ((MAX_IMAGE_WIDTH, 9), (640, 9), (480, 12), (320, 18), (240, 24)):
        if len(data) <= max_bytes:
            break
        data = _jpeg(sheet_path, width, qscale)
    return data, "image/jpeg"


def _poster_bytes(frames: list[str], *, preencoded_jpeg: bool = False) -> bytes | None:
    """Return a JPEG of the first storyboard frame that isn't near-black, else the brightest one."""
    best: tuple[float, str] | None = None
    for frame in frames:
        luma = _mean_luma(frame)
        if luma >= MIN_POSTER_LUMA:
            best = (luma, frame)
            break
        if best is None or luma > best[0]:
            best = (luma, frame)
    if best is None:
        return None
    if preencoded_jpeg:
        with open(best[1], "rb") as fh:
            raw = fh.read()
        if raw[:2] == b"\xff\xd8":
            return raw
    return _jpeg(best[1], POSTER_WIDTH, 6)


def _coerce_probe_info(input_path: str, probe_info: Any) -> Any:
    """Reuse already-available render metadata when complete, avoiding a redundant ffprobe."""
    from .models import VideoInfo

    if isinstance(probe_info, VideoInfo):
        return probe_info
    if not isinstance(probe_info, dict):
        return None
    duration = probe_info.get("duration")
    fps = probe_info.get("fps")
    codec = probe_info.get("codec") or probe_info.get("video_codec")
    width = probe_info.get("width")
    height = probe_info.get("height")
    if (width is None or height is None) and isinstance(probe_info.get("resolution"), str):
        parts = probe_info["resolution"].lower().split("x", 1)
        if len(parts) == 2 and parts[0].isdigit() and parts[1].isdigit():
            width, height = int(parts[0]), int(parts[1])
    if (
        isinstance(duration, (int, float))
        and not isinstance(duration, bool)
        and duration > 0
        and isinstance(width, int)
        and not isinstance(width, bool)
        and width > 0
        and isinstance(height, int)
        and not isinstance(height, bool)
        and height > 0
        and isinstance(fps, (int, float))
        and not isinstance(fps, bool)
        and fps > 0
        and isinstance(codec, str)
        and codec.strip()
    ):
        size_bytes = probe_info.get("size_bytes")
        if not isinstance(size_bytes, int) or isinstance(size_bytes, bool) or size_bytes <= 0:
            try:
                size_bytes = os.path.getsize(input_path)
            except OSError:
                size_bytes = None
        return VideoInfo(
            path=input_path,
            duration=float(duration),
            width=width,
            height=height,
            fps=float(fps),
            codec=codec.strip(),
            size_bytes=size_bytes,
        )
    return None


def _single_frame_command(input_path: str, output_path: str) -> list[str]:
    return [
        "-i",
        input_path,
        "-frames:v",
        "1",
        "-vf",
        f"scale=w='min({POSTER_WIDTH},iw)':h=-2,format=yuvj420p",
        "-q:v",
        "6",
        "-y",
        output_path,
    ]


_SEEK_SAMPLING_MAX_FRAMES = 16
_SEEK_SAMPLING_MIN_DURATION = 30.0


def _sheet_and_frames_command(
    input_path: str,
    duration: float,
    frame_count: int,
    sheet_path: str,
    frame_pattern: str,
    *,
    seek_sampling: bool = True,
) -> list[str]:
    cols = min(4, frame_count)
    rows = (frame_count + cols - 1) // cols
    tile_w = min(480, max(160, (MAX_IMAGE_WIDTH // cols) & ~1))
    tile_h = max(90, int(tile_w * 9 / 16) & ~1)
    interval = duration / (frame_count + 1)
    use_seek = seek_sampling and frame_count <= _SEEK_SAMPLING_MAX_FRAMES and duration >= _SEEK_SAMPLING_MIN_DURATION
    pad_n = cols * rows - frame_count
    tpad = f"tpad=stop={pad_n}:stop_mode=add:color=black," if (use_seek and pad_n > 0) else ""
    sheet_tail = (
        f"[for_sheet]scale={tile_w}:{tile_h}:force_original_aspect_ratio=decrease,"
        f"pad={tile_w}:{tile_h}:(ow-iw)/2:(oh-ih)/2,{tpad}tile={cols}x{rows},format=yuvj420p[sheet];"
        f"[for_frames]scale=w='min({POSTER_WIDTH},iw)':h=-2,format=yuvj420p[poster_frames]"
    )
    if use_seek:
        inputs: list[str] = []
        trims: list[str] = []
        labels: list[str] = []
        for idx in range(frame_count):
            inputs.extend(["-ss", f"{interval * (idx + 1):.3f}", "-i", input_path])
            trims.append(f"[{idx}:v]trim=end_frame=1,setpts=PTS-STARTPTS[f{idx}]")
            labels.append(f"[f{idx}]")
        filter_complex = (
            ";".join(trims)
            + f";{''.join(labels)}concat=n={frame_count}:v=1:a=0,settb=1/25,setpts=N,fps=25,split=2[for_sheet][for_frames];"
            + sheet_tail
        )
        prefix = inputs
    else:
        fps_expr = f"{1.0 / interval:.6f}"
        filter_complex = f"[0:v]fps={fps_expr},split=2[for_sheet][for_frames];" + sheet_tail
        prefix = ["-ss", f"{interval:.3f}", "-i", input_path]
    return [
        *prefix,
        "-filter_complex",
        filter_complex,
        "-map",
        "[sheet]",
        "-frames:v",
        "1",
        "-q:v",
        "6",
        "-y",
        sheet_path,
        "-map",
        "[poster_frames]",
        "-frames:v",
        str(frame_count),
        "-q:v",
        "6",
        "-y",
        frame_pattern,
    ]


def _extract_sheet_and_frames(
    input_path: str,
    duration: float,
    frame_count: int,
    out_dir: str,
) -> tuple[str | None, list[str]]:
    """Extract contact sheet and poster-sized frames in a single FFmpeg pass."""
    from .ffmpeg_helpers import _run_ffmpeg

    sheet_path = os.path.join(out_dir, "review_sheet.jpg")
    frame_pattern = os.path.join(out_dir, "review_frame_%03d.jpg")

    def _list_frames() -> list[str]:
        return sorted(
            os.path.join(out_dir, name)
            for name in os.listdir(out_dir)
            if name.startswith("review_frame_")
            and name.endswith(".jpg")
            and os.path.getsize(os.path.join(out_dir, name)) > 0
        )

    if frame_count > 1 and duration > 0:
        use_seek = frame_count <= _SEEK_SAMPLING_MAX_FRAMES and duration >= _SEEK_SAMPLING_MIN_DURATION
        need_fallback = not use_seek
        if use_seek:
            try:
                _run_ffmpeg(_sheet_and_frames_command(input_path, duration, frame_count, sheet_path, frame_pattern))
                need_fallback = not (os.path.isfile(sheet_path) and os.path.getsize(sheet_path) > 0 and _list_frames())
            except MCPVideoError:
                need_fallback = True
            if need_fallback:
                for name in os.listdir(out_dir):
                    if name == "review_sheet.jpg" or (name.startswith("review_frame_") and name.endswith(".jpg")):
                        with contextlib.suppress(OSError):
                            os.unlink(os.path.join(out_dir, name))
        if need_fallback:
            cmd = _sheet_and_frames_command(
                input_path, duration, frame_count, sheet_path, frame_pattern, seek_sampling=False
            )
            _run_ffmpeg(cmd)
    else:
        single_frame = os.path.join(out_dir, "review_frame_001.jpg")
        _run_ffmpeg(_single_frame_command(input_path, single_frame))
        sheet_path = single_frame

    frames = _list_frames()
    if not frames:
        fallback = os.path.join(out_dir, "review_frame_001.jpg")
        _run_ffmpeg(_single_frame_command(input_path, fallback))
        if os.path.isfile(fallback) and os.path.getsize(fallback) > 0:
            frames = [fallback]
    sheet = (
        sheet_path
        if os.path.isfile(sheet_path) and os.path.getsize(sheet_path) > 0
        else (frames[0] if frames else None)
    )
    return sheet, frames


def _preview_bytes(input_path: str, duration: float, budget: int) -> bytes | None:
    """Encode a silent low-res H.264 preview that fits in ``budget`` bytes, or None if the cut is too long."""
    from .ffmpeg_helpers import _run_ffmpeg_bytes

    if duration <= 0 or budget <= 0:
        return None
    bitrate = min(MAX_PREVIEW_BITRATE, int(budget * 8 * 0.85 / duration))
    for _attempt in range(2):
        if bitrate < MIN_PREVIEW_BITRATE:
            return None
        width = 480 if bitrate >= 150_000 else 320
        data = _run_ffmpeg_bytes(
            [
                "-i", input_path, "-an",
                "-vf", f"fps=12,scale='min({width},iw)':-2",
                "-c:v", "libx264", "-preset", "veryfast", "-pix_fmt", "yuv420p",
                "-b:v", str(bitrate), "-maxrate", str(bitrate), "-bufsize", str(bitrate * 2),
                "-movflags", "frag_keyframe+empty_moov+default_base_moof",
                "-f", "mp4", "pipe:1",
            ]
        )  # fmt: skip
        if len(data) <= budget:
            return data
        bitrate = int(bitrate * 0.6)
    return None


def _format_duration(seconds: float, fps: float = 24.0) -> str:
    s = max(0.0, float(seconds))
    w = int(s)
    rate = fps if fps > 0 else 24.0
    return f"{w // 3600:02d}:{(w % 3600) // 60:02d}:{w % 60:02d}:{int((s - w) * rate):02d}"


def _format_size(size_bytes: int | None) -> str:
    if not size_bytes:
        return "unknown"
    return f"{size_bytes / (1024 * 1024):.1f} MB"


def _fresh_card_path(input_path: str) -> str:
    """Default card path next to the input; never reuse an existing file (HTML is not overwritable media)."""
    from .paths import _auto_output

    candidate = _auto_output(input_path, "review_card", ext=".html")
    stem, ext = os.path.splitext(candidate)
    n = 2
    while os.path.lexists(candidate):
        candidate = f"{stem}_{n}{ext}"
        n += 1
    return candidate


def final_export_path(input_path: str) -> str:
    """Where Approve & export asks the agent to write the delivered cut: ``<stem>-final.mp4`` (or ``-export.mp4`` if already ``-final``)."""
    stem = os.path.splitext(input_path)[0]
    suffix = "-export.mp4" if stem.endswith("-final") else "-final.mp4"
    return f"{stem}{suffix}"


def _build_review_card_payload(
    input_path: str,
    info: Any,
    input_sha256: str,
    sheet_data: bytes,
    sheet_mime: str,
    audio: str | None = None,
) -> dict[str, Any]:
    name = os.path.basename(input_path)
    codec_label = {"h264": "H.264", "hevc": "H.265", "h265": "H.265", "av1": "AV1", "vp9": "VP9"}.get(
        str(info.codec).lower(), info.codec
    )
    facts = {
        "Duration": _format_duration(info.duration, info.fps or 24.0),
        "Resolution": str(info.resolution).replace("x", "\u00d7"),
        "FPS": f"{info.fps:g}",
        "Codec": codec_label,
    }
    if audio is not None:
        facts["Audio"] = audio
    facts["Size"] = _format_size(info.size_bytes)
    facts["SHA-256"] = input_sha256[:16]
    final_path = final_export_path(input_path)
    final_name = os.path.basename(final_path)
    approve_candidates = (
        f"Approve this cut: {input_path} (sha256:{input_sha256}). video_qc_ops video_release_checkpoint, then video_edit_ops video_export it to {final_path}.",
        f"Approve this cut: {input_path} (sha256:{input_sha256}). video_qc_ops video_release_checkpoint, then video_edit_ops video_export to {final_name}.",
        f"Approve {input_path} (sha256:{input_sha256}): video_qc_ops video_release_checkpoint + video_edit_ops video_export {final_name}",
        f"Approve {name} (sha256:{input_sha256}): video_qc_ops video_release_checkpoint + video_edit_ops video_export {final_name}",
    )
    approve_prompt = next((candidate for candidate in approve_candidates if len(candidate) <= MAX_SEND_TEXT), None)
    approve_label = "Approve & export"
    if approve_prompt is None:
        approve_label = "Inspect export details"
        approve_prompt = (
            f"Inspect the cut (sha256:{input_sha256}). Resolve its exact source and export paths from the review card. "
            "Do not export until I confirm the resolved paths."
        )
    dig_full = f"Show me more detail on {input_path}"
    dig_prompt = dig_full if len(dig_full) <= MAX_SEND_TEXT else f"Show me more detail on {name}"[:MAX_SEND_TEXT]
    retry_full = f"Try a different range of {input_path}"
    retry_prompt = (
        retry_full if len(retry_full) <= MAX_SEND_TEXT else f"Try a different range of {name}"[:MAX_SEND_TEXT]
    )
    actions = [
        (approve_label, approve_prompt),
        *_review_actions(input_path, name, input_sha256, MAX_SEND_TEXT),
        ("Dig in", dig_prompt),
        ("Try another range", retry_prompt),
    ]
    return {
        "title": name,
        "facts": facts,
        "images": [(f"Contact sheet of {name}", sheet_data, sheet_mime)],
        "actions": actions,
        "input_sha256": input_sha256,
    }


def write_review_card(
    input_path: str,
    output_path: str | None = None,
    frame_count: int = 6,
    *,
    probe_info: Any = None,
) -> dict[str, Any]:
    """Write ``<stem>_review_card.html`` (contact sheet + facts + buttons) for chat review."""
    from .engine_probe import probe
    from .ffmpeg_helpers import _atomic_artifact, _open_staged_writer, _validate_input_path

    input_path = _validate_input_path(input_path)
    if frame_count < 1 or frame_count > 100:
        raise MCPVideoError(
            f"frame_count must be between 1 and 100, got {frame_count}",
            error_type="validation_error",
            code="invalid_frame_count",
        )
    if output_path is None:
        output_path = _fresh_card_path(input_path)
    if any(ch in output_path for ch in ('"', "}", "\r", "\n")):
        raise MCPVideoError(
            "Review card output_path cannot contain directive-breaking characters",
            error_type="validation_error",
            code="invalid_parameter",
        )

    info = _coerce_probe_info(input_path, probe_info) or probe(input_path)
    input_sha256 = _sha256_file(input_path)
    with tempfile.TemporaryDirectory(prefix="kinocut_review_card_") as tmp:
        sheet, frames = _extract_sheet_and_frames(input_path, info.duration, frame_count, tmp)
        if sheet is None:
            raise MCPVideoError(
                "Could not extract any frames for the review card",
                error_type="processing_error",
                code="no_frames",
            )
        sheet_data, sheet_mime = _sheet_bytes(sheet, SHEET_BYTES_WITH_PLAYER)
        poster = _poster_bytes(frames, preencoded_jpeg=True)
        # The frames live only as long as this directory, so the shots are read from them here.
        shots = _shot_bytes(frames, info.duration)

    card = _build_review_card_payload(
        input_path, info, input_sha256, sheet_data, sheet_mime, audio=_audio_fact(input_path, info)
    )
    shots_b64 = sum(len(base64.b64encode(data)) for _, data, _ in shots)
    # The playing card swaps the sheet for the shots, so the player is sized against the card without the sheet.
    base_len = len(render_review_card(**{**card, "images": []}).encode("utf-8"))
    poster_b64 = len(base64.b64encode(poster)) if poster else 0
    room = MAX_CARD_BYTES - base_len - poster_b64 - shots_b64 - 400
    video = _preview_bytes(input_path, info.duration, room * 3 // 4)
    if video is None:
        card["facts"]["Preview"] = "too long to play here; open the file to watch it"
    document = render_review_card(**card, video=video, poster=poster, shots=shots)
    with _atomic_artifact(output_path) as staged, _open_staged_writer(staged) as stream:
        stream.write(document.encode("utf-8"))
    return {
        "success": True,
        "operation": "review_card",
        "output_path": output_path,
        "preview_directive": f'::preview{{file="{output_path}"}}',
        "input_sha256": input_sha256,
        "approval_digest": f"sha256:{input_sha256}",
        "frame_count": len(frames),
        "duration": info.duration,
        "resolution": info.resolution,
        "size_bytes": len(document.encode("utf-8")),
        "plays_inline": video is not None,
        "shots": len(shots) if video is not None else 0,
        "audio": card["facts"].get("Audio"),
    }


def attach_review_card(result: dict[str, Any], review: bool) -> dict[str, Any]:
    """Add a review card for the rendered output to a successful media-writing result.

    The edit already succeeded, so a card that cannot be made is reported
    beside the result rather than failing it. What is reported is a stable
    code and the failure's kind; the exception's own text is caller data
    and is never published.
    """
    output_path = result.get("output_path")
    if not review or not result.get("success") or not output_path:
        return result
    try:
        card = write_review_card(output_path, probe_info=result)
    except MCPVideoError as exc:
        result["review_card"] = {
            "created": False,
            "code": exc.code,
            "retryable": exc.error_type == "processing_error",
            "error": exc.to_dict(),
        }
        return result
    except OSError as exc:
        err = MCPVideoError(
            f"Could not write review card: {exception_kind(exc)}",
            error_type="processing_error",
            code="review_card_io_error",
        )
        result["review_card"] = {
            "created": False,
            "code": err.code,
            "retryable": True,
            "error": err.to_dict(),
        }
        return result
    except Exception as exc:
        err = MCPVideoError(
            f"Could not write review card: {exception_kind(exc)}",
            error_type="processing_error",
            code="review_card_failed",
        )
        result["review_card"] = {
            "created": False,
            "code": err.code,
            "retryable": True,
            "error": err.to_dict(),
        }
        return result
    result["review_card"] = {
        "created": True,
        "output_path": card["output_path"],
        "input_sha256": card["input_sha256"],
    }
    result["preview_directive"] = card["preview_directive"]
    return result


_AV_MEDIA_EXTS = frozenset(
    {
        ".mp4",
        ".mov",
        ".webm",
        ".mkv",
        ".avi",
        ".m4v",
        ".ts",
        ".gif",
        ".mp3",
        ".wav",
        ".aac",
        ".m4a",
        ".ogg",
        ".flac",
        ".opus",
    }
)
_IMAGE_MEDIA_EXTS = frozenset({".jpg", ".jpeg", ".png", ".webp", ".bmp"})
_MEDIA_EXTS = _AV_MEDIA_EXTS | _IMAGE_MEDIA_EXTS


def _probe_output_metadata(abs_path: str) -> Any:
    from .engine_probe import probe
    from .publication import preserve_operation_inputs

    with preserve_operation_inputs(), contextlib.suppress(Exception):
        return probe(abs_path)
    return None


def attach_review_metadata(result: dict[str, Any]) -> dict[str, Any]:
    """Attach lightweight probe/sha256 ``review`` + ``media_line`` metadata without proxy encoding."""
    import contextlib

    if not isinstance(result, dict) or result.get("success") is not True:
        return result

    clips = result.get("clips")
    if isinstance(clips, list):
        for clip in clips:
            if isinstance(clip, dict):
                cpath = clip.get("output_path")
                if isinstance(cpath, str) and cpath and os.path.isfile(cpath):
                    ext = os.path.splitext(cpath)[1].lower()
                    if ext in _MEDIA_EXTS:
                        clip.setdefault("media_line", f"MEDIA:{os.path.abspath(cpath)}")

    output_path = result.get("output_path")
    if not isinstance(output_path, str) or not output_path or not os.path.isfile(output_path):
        return result
    ext = os.path.splitext(output_path)[1].lower()
    if ext not in _MEDIA_EXTS:
        return result

    abs_path = os.path.abspath(output_path)
    media_line = f"MEDIA:{abs_path}"
    result.setdefault("media_line", media_line)

    raw_card = result.get("review_card")
    existing_card = raw_card if isinstance(raw_card, dict) else {}
    sha256 = result.get("artifact_sha256") or result.get("sha256") or existing_card.get("input_sha256")
    if not isinstance(sha256, str) or not sha256:
        with contextlib.suppress(OSError):
            sha256 = _sha256_file(abs_path)
    if isinstance(sha256, str) and sha256:
        result.setdefault("artifact_sha256", sha256)

    if "review" in result and isinstance(result["review"], dict):
        result["review"].setdefault("media_line", media_line)
        if isinstance(sha256, str) and sha256:
            result["review"].setdefault("sha256", sha256)
        return result

    info = _coerce_probe_info(abs_path, result)
    if info is None and ext in _AV_MEDIA_EXTS:
        info = _probe_output_metadata(abs_path)

    review_meta: dict[str, Any] = {
        "output_path": abs_path,
        "media_line": media_line,
    }
    if isinstance(sha256, str) and sha256:
        review_meta["sha256"] = sha256
    if info is not None:
        review_meta.update(
            {
                "duration": info.duration,
                "resolution": info.resolution,
                "width": info.width,
                "height": info.height,
                "fps": info.fps,
                "codec": info.codec,
                "size_bytes": info.size_bytes,
            }
        )
    else:
        with contextlib.suppress(OSError):
            review_meta["size_bytes"] = os.path.getsize(abs_path)
    for key in ("audio_lufs", "lufs", "caption_qa", "qc_verdict", "verdict", "passed"):
        if key in result and result[key] is not None:
            review_meta[key] = result[key]
    result["review"] = review_meta
    return result
