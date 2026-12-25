"""Self-contained zero-network review surface and blinded A/B comparator."""

from __future__ import annotations

import hashlib
import json
import math
import re
import secrets
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..errors import MCPVideoError
from ..ffmpeg_helpers import (
    _atomic_artifact,
    _open_staged_writer,
    _validate_artifact_location,
    _validate_artifact_path,
)
from ..film_chemistry_themes import (
    DEFAULT_FILM_CHEMISTRY_SYSTEM,
    DEFAULT_HALATION,
    DEFAULT_PRESENCE,
    FILM_CHEMISTRY_SYSTEMS,
    build_all_states_css,
    build_bath_inspector_html,
    build_review_theme_bootstrap_js,
    get_lab_crest_svg,
    resolve_active_theme,
)
from ..validation_errors import rejected_value

DEFECT_TAGS: tuple[str, ...] = (
    "caption_overflow",
    "audio_clipping",
    "bad_crop",
    "av_desync",
    "awkward_cut",
    "end_card_collision",
    "jittery_pan",
    "visual_artifact",
)
STANDBY_PLACEHOLDER = "Waiting for timeline.json — serve this session over HTTP or drop a rendered cut."
_SAFE_NAME_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9._-]*$")

_STANDBY_APERTURE_HTML = (
    '<div class="standby-aperture">'
    '<span class="standby-frame-tag">Open Gate</span>'
    '<p class="standby-title">No cut loaded yet</p>'
    '<p class="standby-sub">Serve this folder over HTTP alongside timeline.json, or pass ?media=clip.mp4</p>'
    "</div>"
)

_SURFACE_CSS = """*{box-sizing:border-box}html,body{max-width:100%;overflow-x:hidden}
body{margin:0;padding:.65rem 1rem 2.75rem;min-height:100vh;background-color:var(--kc-bg-void);color:var(--kc-text);font:400 .88rem/1.45 var(--kc-font-body)}
.shell{position:relative;z-index:2;max-width:1440px;margin:0 auto;display:flex;flex-direction:column;gap:.65rem;min-width:0}
.topbar-bezel{z-index:30}.topbar{position:relative;z-index:30;min-height:52px;padding:.35rem .85rem;display:flex;align-items:center;justify-content:space-between;gap:.75rem;overflow:visible;border-radius:var(--kc-radius)}
.brand,.topbar-right{display:flex;align-items:center;gap:.6rem;min-width:0}
.crest-well{width:30px;height:30px;flex:0 0 30px;display:grid;place-items:center;border-radius:var(--kc-radius-sm);color:var(--kc-accent);box-shadow:inset 0 1px 0 var(--kc-meniscus-top),0 0 0 1px var(--kc-line)}
.crest-well svg{width:18px;height:18px;display:block}
h1{margin:0;font:600 1rem/1.1 var(--kc-font-display);letter-spacing:-.01em;color:var(--kc-text);white-space:nowrap}
.status-pill{display:inline-flex;align-items:center;gap:.45rem;min-height:30px;padding:.24rem .62rem;border-radius:var(--kc-radius-sm);font:500 .75rem/1.2 var(--kc-font-body);color:var(--kc-muted);box-shadow:inset 0 0 0 1px var(--kc-line);max-width:340px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
#status{margin:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.kc-led{width:6px;height:6px;flex:0 0 6px;border-radius:50%;background:var(--kc-dim);transition:background 200ms var(--kc-ease-out),box-shadow 200ms var(--kc-ease-out)}
.kc-led.is-live{background:var(--kc-accent);box-shadow:0 0 8px var(--kc-accent)}.kc-led.is-err{background:var(--kc-err-fg);box-shadow:0 0 8px var(--kc-err-fg)}
.kc-inspector-trigger{min-height:40px;padding:.34rem .7rem;background:rgb(var(--kc-depth-tint-rgb-2)/.28);border:1px solid var(--kc-line);font:500 .75rem var(--kc-font-body)}
.workbench{display:flex;flex-direction:column;gap:.65rem;min-width:0}
.hero-stage-wrap{position:relative;width:100%;min-width:0;display:flex;justify-content:center}
.hero-stage-wrap::before{content:"";position:absolute;inset:-14px 4% -10px;z-index:0;pointer-events:none;border-radius:24px;background:radial-gradient(ellipse 68% 58% at 50% 48%,rgba(var(--kc-accent-rgb),.16),transparent 72%);filter:blur(26px);opacity:calc(.28 + .48 * var(--kc-halation))}
.hero-stage-bezel{position:relative;z-index:1;width:100%;display:flex;justify-content:center;border-radius:calc(var(--kc-radius) + 3px)}
.gate-frame{position:relative;aspect-ratio:16/9;width:100%;max-width:100%;max-height:min(72vh,760px);margin:0 auto;border-radius:var(--kc-radius);overflow:hidden;background:rgb(var(--kc-depth-tint-rgb-2)/.26);box-shadow:inset 0 1px 0 var(--kc-meniscus-top),0 0 0 1px var(--kc-line)}
.gate-frame.has-media{width:auto;height:min(72vh,760px);max-width:100%;background:transparent}
.gate-frame video{position:relative;z-index:1;display:block;width:100%;height:100%;object-fit:contain;background:transparent}.gate-frame:not(.has-media) video{opacity:0;pointer-events:none}
.gate-standby{position:absolute;inset:0;z-index:2;display:flex;align-items:center;justify-content:center;padding:1.5rem;background:linear-gradient(155deg,rgb(var(--kc-depth-tint-rgb)/.22),rgb(var(--kc-depth-tint-rgb-2)/.16));backdrop-filter:blur(10px) saturate(145%);-webkit-backdrop-filter:blur(10px) saturate(145%);pointer-events:none;transition:opacity 220ms var(--kc-ease-out)}
.gate-frame.has-media .gate-standby{opacity:0;visibility:hidden}
.standby-aperture{display:flex;flex-direction:column;align-items:center;justify-content:center;gap:.45rem;width:min(82%,560px);min-height:190px;padding:1.5rem 2rem;text-align:center;border-radius:var(--kc-radius);border:1px solid var(--kc-line);background:rgb(var(--kc-depth-tint-rgb)/.14);box-shadow:inset 0 1px 0 var(--kc-meniscus-top)}
.standby-frame-tag{font:500 .72rem/1 var(--kc-font-mono);color:var(--kc-accent);letter-spacing:.04em}
.standby-title{margin:0;font:600 1.05rem/1.25 var(--kc-font-display);color:var(--kc-text)}.standby-sub{margin:0;max-width:42ch;font:400 .8rem/1.45 var(--kc-font-body);color:var(--kc-muted)}
.transport-dock{position:absolute;left:.85rem;right:.85rem;bottom:.85rem;z-index:6;padding:.45rem .65rem;border-radius:var(--kc-radius);display:flex;align-items:center;gap:.4rem;min-width:0;box-shadow:inset 0 1px 0 var(--kc-meniscus-top),0 0 0 1px var(--kc-line),0 12px 32px rgb(0 0 0/.32);transition:opacity 220ms var(--kc-ease-out),transform 220ms var(--kc-ease-out)}
.gate-frame.is-playing.is-idle .transport-dock{opacity:0;transform:translateY(6px);pointer-events:none}
.gate-frame:hover .transport-dock,.gate-frame:focus-within .transport-dock,.gate-frame:not(.is-playing) .transport-dock{opacity:1;transform:translateY(0);pointer-events:auto}
button,select{min-height:40px;padding:.38rem .75rem;border-radius:var(--kc-radius-sm);border:1px solid var(--kc-line);background:rgb(var(--kc-depth-tint-rgb)/.28);color:var(--kc-text);font:500 .8rem/1.15 var(--kc-font-body);cursor:pointer;backdrop-filter:blur(12px) saturate(155%);-webkit-backdrop-filter:blur(12px) saturate(155%);box-shadow:inset 0 1px 0 var(--kc-meniscus-top);transition:border-color 150ms var(--kc-ease-out),background 150ms var(--kc-ease-out),transform 120ms var(--kc-ease-out)}
.icon-btn{min-width:44px;min-height:44px;padding:0 .65rem;display:inline-flex;align-items:center;justify-content:center;font-weight:600}
button:hover{border-color:var(--kc-accent);background:rgba(var(--kc-accent-rgb),.14)}button:active{transform:translateY(1px)}
button.primary,button.active{border-color:var(--kc-accent);background:linear-gradient(180deg,rgba(var(--kc-accent-rgb),.24),rgba(var(--kc-accent-rgb),.11));color:var(--kc-text);font-weight:600;box-shadow:inset 0 1px 0 var(--kc-meniscus-top)}
button.primary:hover,button.active:hover{background:linear-gradient(180deg,rgba(var(--kc-accent-rgb),.32),rgba(var(--kc-accent-rgb),.17))}
button.quiet{background:transparent;border-color:var(--kc-line);color:var(--kc-muted)}
button:focus-visible,select:focus-visible,input:focus-visible,summary:focus-visible,.wipe-divider:focus-visible{outline:2px solid var(--kc-accent);outline-offset:2px}
.tc-readout{font:500 .78rem/1 var(--kc-font-mono);font-variant-numeric:tabular-nums;color:var(--kc-text);padding:.38rem .58rem;border-radius:var(--kc-radius-sm);box-shadow:inset 0 0 0 1px var(--kc-line);min-width:6.6rem;text-align:center;white-space:nowrap}
.scrub-wrap{flex:1 1 160px;min-width:100px;display:flex;align-items:center}
.badge{font:500 .72rem/1.15 var(--kc-font-mono);padding:.26rem .5rem;border-radius:var(--kc-radius-sm);color:var(--kc-muted);box-shadow:inset 0 0 0 1px var(--kc-line);font-variant-numeric:tabular-nums;white-space:nowrap}
.telemetry-ribbon{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:.65rem;min-width:0;align-items:stretch}
.ribbon-pod{padding:.6rem .85rem;border-radius:var(--kc-radius);display:flex;flex-direction:column;gap:.45rem;justify-content:center;min-width:0;height:100%;box-shadow:inset 0 1px 0 var(--kc-meniscus-top),0 0 0 1px var(--kc-line)}
.section-label{font:500 .75rem/1.2 var(--kc-font-body);color:var(--kc-muted);margin:0;letter-spacing:0}
.stat-row{display:flex;flex-wrap:wrap;align-items:center;gap:.6rem 1.25rem}.stat-item{display:flex;align-items:baseline;gap:.42rem;min-width:0}
.stat-label{font:500 .72rem/1.1 var(--kc-font-body);color:var(--kc-dim);margin:0}.stat-value{font:500 .8rem/1.1 var(--kc-font-mono);font-variant-numeric:tabular-nums;color:var(--kc-text);margin:0}
.stem-list{display:flex;flex-wrap:wrap;gap:.5rem}
.stem-btn{flex:1 1 150px;min-height:40px;display:flex;align-items:center;justify-content:space-between;gap:.5rem;padding:.38rem .68rem;border-radius:var(--kc-radius-sm);border:1px solid var(--kc-line);background:rgb(var(--kc-depth-tint-rgb-2)/.22);color:var(--kc-muted);font:500 .78rem/1.1 var(--kc-font-body)}
.stem-btn.active{border-color:var(--kc-accent);color:var(--kc-text);background:rgba(var(--kc-accent-rgb),.14)}
.timeline-drawer{border-radius:var(--kc-radius);overflow:hidden;min-width:0;box-shadow:inset 0 1px 0 var(--kc-meniscus-top),0 0 0 1px var(--kc-line)}
.timeline-drawer>summary{min-height:40px;padding:.5rem .85rem;display:flex;align-items:center;justify-content:space-between;cursor:pointer;font:500 .75rem/1.2 var(--kc-font-body);color:var(--kc-muted);list-style:none}
.timeline-drawer>summary::-webkit-details-marker{display:none}.timeline-drawer>summary::after{content:"+";color:var(--kc-accent);font:400 1rem/1 var(--kc-font-mono)}.timeline-drawer[open]>summary::after{content:"\\2212"}
.drawer-meta{font:400 .72rem/1 var(--kc-font-mono);color:var(--kc-dim);margin-left:auto;margin-right:.6rem}
pre{margin:0;padding:.7rem .85rem;max-height:220px;overflow:auto;background:rgb(var(--kc-depth-tint-rgb-2)/.42);color:var(--kc-text);border-top:1px solid var(--kc-line);font:.74rem/1.48 var(--kc-font-mono);overflow-wrap:anywhere;white-space:pre-wrap}
.hidden{display:none!important}
.ab-toolbar{padding:.48rem .8rem;border-radius:var(--kc-radius);display:flex;flex-wrap:wrap;align-items:center;justify-content:space-between;gap:.6rem;box-shadow:inset 0 1px 0 var(--kc-meniscus-top),0 0 0 1px var(--kc-line)}
.ab-layout-toggle{display:inline-flex;gap:.25rem;padding:2px;border-radius:var(--kc-radius-sm);box-shadow:inset 0 0 0 1px var(--kc-line)}
.ab-layout-toggle button{min-height:36px;padding:.24rem .68rem;border:0;background:transparent;box-shadow:none;font-size:.76rem}.ab-layout-toggle button.active{background:rgba(var(--kc-accent-rgb),.20);color:var(--kc-text)}
.ab-stage-wrap{margin-top:.6rem}
.ab-stage{position:relative;width:min(100%,calc(480px * var(--kc-media-aspect,1.7778)));max-height:min(54vh,480px);aspect-ratio:var(--kc-media-aspect,16/9);margin:0 auto;border-radius:var(--kc-radius);overflow:hidden;background:rgb(var(--kc-depth-tint-rgb-2)/.24);box-shadow:inset 0 1px 0 var(--kc-meniscus-top),0 0 0 1px var(--kc-line);user-select:none;--wipe-pct:50%}
.ab-stage .panel{position:absolute;inset:0;padding:0;margin:0;border-radius:0;background:transparent;min-width:0}
.ab-stage .panel video{display:block;width:100%;height:100%;object-fit:contain;background:transparent;border-radius:0}
.ab-stage #panelB{clip-path:inset(0 0 0 var(--wipe-pct,50%))}
.wipe-divider{position:absolute;top:0;bottom:0;left:var(--wipe-pct,50%);z-index:8;width:28px;margin-left:-14px;display:flex;align-items:center;justify-content:center;cursor:ew-resize;touch-action:none}
.wipe-divider::before{content:"";position:absolute;top:0;bottom:0;left:50%;width:1.5px;margin-left:-.75px;background:var(--kc-accent);box-shadow:0 0 10px rgba(var(--kc-accent-rgb),.45)}
.wipe-knob{position:relative;width:30px;height:44px;border-radius:var(--kc-radius-sm);display:flex;align-items:center;justify-content:center;font:600 .78rem/1 var(--kc-font-mono);color:var(--kc-text);background:rgb(var(--kc-depth-tint-rgb)/.55);backdrop-filter:blur(18px) saturate(175%);-webkit-backdrop-filter:blur(18px) saturate(175%);box-shadow:inset 0 1px 0 var(--kc-meniscus-top),0 0 0 1px var(--kc-accent),0 6px 20px rgb(0 0 0/.35)}
.ab-corner-tag{position:absolute;top:.7rem;z-index:5;padding:.24rem .58rem;border-radius:var(--kc-radius-sm);font:500 .74rem/1.1 var(--kc-font-body);color:var(--kc-text);background:rgb(var(--kc-depth-tint-rgb)/.46);backdrop-filter:blur(14px) saturate(160%);-webkit-backdrop-filter:blur(14px) saturate(160%);box-shadow:inset 0 1px 0 var(--kc-meniscus-top),0 0 0 1px var(--kc-line);pointer-events:none}
.ab-corner-tag.tag-a{left:.7rem}.ab-corner-tag.tag-b{right:.7rem}
.ab-stage.is-side{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:.65rem;width:100%;aspect-ratio:auto;max-height:none;background:transparent;box-shadow:none;overflow:visible}
.ab-stage.is-side .panel{position:relative;inset:auto;padding:.55rem;border-radius:var(--kc-radius);box-shadow:inset 0 1px 0 var(--kc-meniscus-top),0 0 0 1px var(--kc-line);background:rgb(var(--kc-depth-tint-rgb)/.20)}
.ab-stage.is-side #panelB{clip-path:none}.ab-stage.is-side .panel video{aspect-ratio:16/9;max-height:min(54vh,480px);border-radius:var(--kc-radius-sm)}
.ab-stage.is-side .wipe-divider{display:none}.ab-stage.is-side .ab-corner-tag{position:static;display:inline-flex;margin-bottom:.4rem}
.ab-controls{display:flex;flex-wrap:wrap;gap:.45rem;align-items:center;padding:.5rem .75rem;border-radius:var(--kc-radius);margin-top:.6rem;box-shadow:inset 0 1px 0 var(--kc-meniscus-top),0 0 0 1px var(--kc-line)}
.ab-bottom-grid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:.65rem;margin-top:.6rem}
.defects-panel{padding:.55rem .75rem;border-radius:var(--kc-radius);box-shadow:inset 0 1px 0 var(--kc-meniscus-top),0 0 0 1px var(--kc-line);display:flex;flex-direction:column;gap:.4rem}
.defects-box{display:flex;flex-wrap:wrap;gap:.35rem;font:400 .74rem var(--kc-font-body);color:var(--kc-muted)}
.defects-box label{display:inline-flex;align-items:center;gap:.35rem;min-height:32px;padding:.2rem .52rem;border-radius:var(--kc-radius-sm);box-shadow:inset 0 0 0 1px var(--kc-line);cursor:pointer;background:rgb(var(--kc-depth-tint-rgb-2)/.22)}
.defects-box label:has(input:checked){box-shadow:inset 0 0 0 1px var(--kc-accent);color:var(--kc-text);background:rgba(var(--kc-accent-rgb),.12)}
.vote-bar{display:flex;flex-wrap:wrap;gap:.5rem;align-items:center;margin-top:.65rem}.vote-bar .vote-primary{min-height:44px;padding:.45rem 1.25rem;font-weight:600}.vote-bar .vote-spacer{flex:1 1 auto}
.bottom-rail{position:fixed;left:0;right:0;bottom:0;z-index:25;height:30px;padding:0 1rem;border-top:1px solid var(--kc-line);display:flex;align-items:center;justify-content:space-between;gap:.65rem;font:400 .72rem/1 var(--kc-font-body);color:var(--kc-muted)}
.rail-group{display:inline-flex;align-items:center;gap:.5rem;min-width:0;white-space:nowrap}.rail-sep{color:var(--kc-dim)}.rail-strong{color:var(--kc-text);font-weight:500}.rail-mono{font-family:var(--kc-font-mono);font-variant-numeric:tabular-nums}
@media (max-width:900px){.telemetry-ribbon,.ab-bottom-grid,.ab-stage.is-side{grid-template-columns:minmax(0,1fr)}.gate-frame.has-media{height:auto;width:100%}.transport-dock{flex-wrap:wrap;position:static;margin-top:.5rem}.gate-frame.is-playing.is-idle .transport-dock{opacity:1;pointer-events:auto;transform:none}}
@media (max-width:600px){body{padding:.45rem .45rem 3.4rem}.topbar{flex-wrap:wrap}.bottom-rail{height:auto;padding:.4rem .6rem;flex-wrap:wrap;font-size:.68rem}}
@media (forced-colors:active){.kc-led.is-live,.kc-led.is-err{box-shadow:none;border:1px solid CanvasText}.status-pill,.badge,.stem-btn,.tc-readout{border:1px solid CanvasText;box-shadow:none}}"""

_REVIEW_JS = """const params = new URLSearchParams(location.search); __FILM_THEME_INIT_JS__
const FORMULAS = {'silver-halide':'AgBr · Gelatin-Silver · Na₂SeO₃','ecn2-bath':'500T · Remjet · Amber / Cyan','safelight-fixer':'650nm Ortho · Deep Oxblood Ruby'};
const DEFECT_LABELS = {caption_overflow:'Caption overflow',audio_clipping:'Audio clipping',bad_crop:'Bad crop',av_desync:'A/V desync',awkward_cut:'Awkward cut',end_card_collision:'End-card collision',jittery_pan:'Jittery pan',visual_artifact:'Visual artifact'};
const STANDBY_MSG = __STANDBY_MSG__;
const safeFilename = (v) => (v && /^[a-z0-9]/i.test(v) && !/[^a-z0-9._-]/i.test(v) ? v : null);
const byId = (id) => (typeof document !== 'undefined' && typeof document.getElementById === 'function' ? document.getElementById(id) : null);
const setCls = (el, cls, on) => { if (el && el.classList && typeof el.classList.toggle === 'function') el.classList.toggle(cls, on); };
const on = (id, ev, fn) => { const el = byId(id); if (el && typeof el.addEventListener === 'function') el.addEventListener(ev, fn); };
function fmtTc(sec, fps) {
  const s = Number.isFinite(sec) && sec > 0 ? sec : 0, f = Number.isFinite(fps) && fps > 0 ? fps : 24, w = Math.floor(s);
  return [Math.floor(w / 3600), Math.floor((w % 3600) / 60), w % 60, Math.floor((s - w) * f)].map((n) => String(n).padStart(2, '0')).join(':');
}
function syncRailTheme() {
  const root = typeof document !== 'undefined' && document.documentElement;
  const sys = (root && root.dataset && root.dataset.kcTheme) || 'safelight-fixer';
  const rf = byId('railFormula'); if (rf) rf.textContent = FORMULAS[sys] || sys;
  const rd = byId('railDensity'), pSl = byId('kcPresenceSlider');
  if (rd) rd.textContent = pSl ? Math.round(Number(pSl.value || 0.68) * 100) + '%' : '68%';
  const tCrest = byId('kcTriggerCrest');
  const brandCrest = typeof document !== 'undefined' && typeof document.querySelector === 'function' ? document.querySelector('.crest-well') : null;
  if (tCrest && brandCrest && tCrest.innerHTML) brandCrest.innerHTML = tCrest.innerHTML;
}
function setGateState(label, live, isErr) {
  const gs = byId('gateStateVal'); if (gs) gs.textContent = label;
  [byId('topLed'), byId('railLed')].forEach((led) => { setCls(led, 'is-live', !!live); setCls(led, 'is-err', !!isErr); });
}
function enterStandby() {
  if (status) status.textContent = 'Standby · waiting for cut';
  if (out && !loadedOnce) out.textContent = STANDBY_MSG;
  setGateState('Standby', false, false);
}
function fitAspect(container, video) {
  if (!container || !video || !container.style) return;
  if (video.videoWidth > 0 && video.videoHeight > 0) {
    const ratio = (video.videoWidth / video.videoHeight).toFixed(4);
    container.style.aspectRatio = video.videoWidth + ' / ' + video.videoHeight;
    if (typeof container.style.setProperty === 'function') container.style.setProperty('--kc-media-aspect', ratio);
  }
}
const timelineUrl = safeFilename(params.get('timeline')) || __DEFAULT_TIMELINE__;
const mediaUrl = safeFilename(params.get('media'));
const sessionUrl = safeFilename(params.get('session')) || __DEFAULT_SESSION__;
const status = byId('status'), out = byId('out'), player = byId('player'), gateFrame = byId('gateFrame');
let pollTimer = null, idleTimer = null, abActive = false, loadedOnce = false, lastTimelineRaw = '', singleFps = 24;
let abKeyHandler = null;
const markHasMedia = () => setCls(gateFrame, 'has-media', true);
if (mediaUrl && player) { player.src = mediaUrl; markHasMedia(); }
syncRailTheme();
if (typeof document !== 'undefined' && typeof document.addEventListener === 'function') {
  document.addEventListener('click', syncRailTheme); document.addEventListener('input', syncRailTheme);
}
function wakeDock() {
  setCls(gateFrame, 'is-idle', false);
  if (idleTimer !== null && typeof clearTimeout === 'function') { clearTimeout(idleTimer); idleTimer = null; }
  if (player && !player.paused && typeof setTimeout === 'function') idleTimer = setTimeout(() => setCls(gateFrame, 'is-idle', true), 2400);
}
function setSingleBus(n) {
  for (let i = 1; i <= 9; i++) {
    const b = byId('track' + i), led = byId('stem' + i);
    if (b) { setCls(b, 'active', i === n); if (typeof b.setAttribute === 'function') b.setAttribute('aria-pressed', i === n ? 'true' : 'false'); }
    if (led) setCls(led, 'is-live', i === n);
  }
  const busEl = byId('audioBusVal'); if (busEl) busEl.textContent = 'Track ' + n;
  if (player && player.audioTracks && typeof player.audioTracks.length === 'number') {
    for (let i = 0; i < player.audioTracks.length; i++) player.audioTracks[i].enabled = i === n - 1;
  }
}
function updateSingleTc() {
  if (!player) return;
  const t = player.currentTime || 0, stc = byId('singleTimecode'), scrub = byId('singleScrub');
  if (stc) stc.textContent = fmtTc(t, singleFps);
  if (scrub) scrub.value = String(t);
}
function singleTogglePlay() {
  if (!player) return;
  if (player.paused) { if (player.play) player.play(); } else if (player.pause) player.pause();
}
function singleStep(dir) {
  if (!player) return;
  if (player.pause) player.pause();
  player.currentTime = Math.max(0, (player.currentTime || 0) + dir / singleFps);
  updateSingleTc();
}
function toggleMute() {
  if (!player) return;
  player.muted = !player.muted;
  const mb = byId('muteBtn'); if (mb) { mb.textContent = player.muted ? 'Unmute' : 'Mute'; if (mb.setAttribute) mb.setAttribute('aria-pressed', player.muted ? 'true' : 'false'); }
}
function toggleFullscreen() {
  const doc = typeof document !== 'undefined' ? document : null;
  if (!doc || !gateFrame) return;
  if (doc.fullscreenElement && doc.exitFullscreen) doc.exitFullscreen(); else if (gateFrame.requestFullscreen) gateFrame.requestFullscreen();
}
if (player && typeof player.addEventListener === 'function') {
  player.addEventListener('loadeddata', () => { markHasMedia(); setGateState('Ready', true, false); updateSingleTc(); });
  player.addEventListener('loadedmetadata', () => { fitAspect(gateFrame, player); const sc = byId('singleScrub'); if (sc && Number.isFinite(player.duration)) sc.max = String(player.duration); updateSingleTc(); });
  player.addEventListener('play', () => { markHasMedia(); setCls(gateFrame, 'is-playing', true); const pb = byId('playPause'); if (pb) pb.textContent = 'Pause'; setGateState('Playing', true, false); wakeDock(); });
  player.addEventListener('pause', () => { setCls(gateFrame, 'is-playing', false); setCls(gateFrame, 'is-idle', false); const pb = byId('playPause'); if (pb) pb.textContent = 'Play'; if (loadedOnce || mediaUrl) setGateState('Paused', false, false); });
  player.addEventListener('timeupdate', updateSingleTc);
}
if (gateFrame && typeof gateFrame.addEventListener === 'function') { gateFrame.addEventListener('pointermove', wakeDock); gateFrame.addEventListener('mouseenter', wakeDock); }
on('playPause', 'click', singleTogglePlay); on('backFrame', 'click', () => singleStep(-1)); on('forwardFrame', 'click', () => singleStep(1)); on('muteBtn', 'click', toggleMute); on('fsBtn', 'click', toggleFullscreen);
on('singleScrub', 'input', () => { const sc = byId('singleScrub'); if (player) { player.currentTime = Math.max(0, Number((sc && sc.value) || 0)); updateSingleTc(); } });
for (let i = 1; i <= 9; i++) { const n = i; on('track' + n, 'click', () => setSingleBus(n)); }
if (typeof document !== 'undefined' && typeof document.addEventListener === 'function') {
  document.addEventListener('keydown', (ev) => {
    const tag = ev && ev.target && ev.target.tagName ? ev.target.tagName.toLowerCase() : '';
    if (tag === 'input' || tag === 'textarea' || tag === 'select' || (ev && ev.target && ev.target.id === 'wipeDivider')) return;
    if (abActive && abKeyHandler) { abKeyHandler(ev); return; }
    if (ev.key === ' ') { if (ev.preventDefault) ev.preventDefault(); singleTogglePlay(); }
    else if (ev.key === 'ArrowLeft') { if (ev.preventDefault) ev.preventDefault(); singleStep(-1); }
    else if (ev.key === 'ArrowRight') { if (ev.preventDefault) ev.preventDefault(); singleStep(1); }
    else if (ev.key >= '1' && ev.key <= '9') setSingleBus(Number(ev.key));
    else if (ev.key === 'm' || ev.key === 'M') toggleMute(); else if (ev.key === 'f' || ev.key === 'F') toggleFullscreen();
  });
}
async function load() {
  if (abActive) return;
  if (typeof location !== 'undefined' && location.protocol === 'file:') { enterStandby(); return; }
  try {
    const res = await fetch(timelineUrl + '?t=' + Date.now(), { cache: 'no-store' }); if (abActive) return;
    if (res && res.ok === false) { if (res.status === 404 && !loadedOnce) { enterStandby(); return; } if (status) status.textContent = 'Timeline HTTP ' + res.status; setGateState('HTTP ' + res.status, false, true); return; }
    const raw = res && typeof res.text === 'function' ? await res.text() : JSON.stringify(await res.json()); if (abActive || (raw === lastTimelineRaw && loadedOnce)) return;
    const data = JSON.parse(raw); lastTimelineRaw = raw; loadedOnce = true; const parsedFps = Number(data && data.fps);
    if (Number.isFinite(parsedFps) && parsedFps > 0) { singleFps = parsedFps; const sc = byId('singleScrub'); if (sc) sc.step = String(1 / singleFps); const fv = byId('fpsVal'); if (fv) fv.textContent = String(Number(singleFps.toFixed(3))); }
    if (out) out.textContent = JSON.stringify(data, null, 2); const dm = byId('manifestMeta'); if (dm) dm.textContent = raw.length + ' B';
    if (status) status.textContent = 'Loaded ' + timelineUrl + ' · just now'; setGateState('Active', true, false);
  } catch (e) {
    if (abActive) return;
    if (e && e.name === 'SyntaxError') { if (status) status.textContent = 'Invalid JSON in ' + timelineUrl; setGateState('JSON error', false, true); } else if (!loadedOnce) enterStandby();
  }
}
function startSingleTimeline() { if (abActive) return; if (typeof location !== 'undefined' && location.protocol === 'file:') { enterStandby(); return; } load(); pollTimer = setInterval(load, 2000); }
if (typeof window !== 'undefined' && typeof document.addEventListener === 'function' && sessionUrl) {
  (async function initBlindedAB() {
    const singleSection = byId('singleSection'), abSection = byId('abSection'), pairSelect = byId('pairSelect');
    const playerA = byId('playerA'), playerB = byId('playerB'), scrubBar = byId('scrubBar'), abStage = byId('abStage');
    const timeLabel = byId('timeLabel'), commitmentBadge = byId('commitmentBadge'), abVotesOut = byId('abVotesOut');
    const divider = byId('wipeDivider');
    if (!abSection || !playerA || !playerB) { startSingleTimeline(); return; }
    let session = null;
    try {
      const res = await fetch(sessionUrl + '?t=' + Date.now(), { cache: 'no-store' });
      if (res && res.ok === false) { startSingleTimeline(); return; }
      session = await res.json();
    } catch (_) { startSingleTimeline(); return; }
    if (!session || !Array.isArray(session.pairs) || session.pairs.length === 0) { startSingleTimeline(); return; }
    abActive = true;
    if (pollTimer !== null && typeof clearInterval === 'function') { clearInterval(pollTimer); pollTimer = null; }
    if (status) status.textContent = 'Blinded A/B · ' + session.pairs.length + ' pair' + (session.pairs.length === 1 ? '' : 's');
    setGateState('Blinded A/B', true, false);
    const rc = byId('railCommit'); if (rc) rc.textContent = '0/' + session.pairs.length + ' committed';
    setCls(singleSection, 'hidden', true); setCls(abSection, 'hidden', false);
    let activeAudio = 'A', currentIdx = 0, wipePct = 50, dragging = false;
    const votesByPair = {};
    const setWipe = (pct) => {
      wipePct = Math.max(0, Math.min(100, Number(pct)));
      if (abStage && abStage.style && abStage.style.setProperty) abStage.style.setProperty('--wipe-pct', wipePct.toFixed(2) + '%');
      if (divider && divider.setAttribute) divider.setAttribute('aria-valuenow', String(Math.round(wipePct)));
    };
    const updateWipeFromEvent = (ev) => {
      if (!abStage || typeof abStage.getBoundingClientRect !== 'function') return;
      const r = abStage.getBoundingClientRect(); if (r.width > 0) setWipe(((ev.clientX - r.left) / r.width) * 100);
    };
    if (divider && typeof divider.addEventListener === 'function') {
      divider.addEventListener('pointerdown', (ev) => { dragging = true; if (divider.setPointerCapture && ev.pointerId !== undefined) divider.setPointerCapture(ev.pointerId); updateWipeFromEvent(ev); });
      divider.addEventListener('pointermove', (ev) => { if (dragging) updateWipeFromEvent(ev); });
      divider.addEventListener('pointerup', () => { dragging = false; });
      divider.addEventListener('pointercancel', () => { dragging = false; });
      divider.addEventListener('keydown', (ev) => {
        if (ev.key === 'ArrowLeft') { if (ev.preventDefault) ev.preventDefault(); setWipe(wipePct - 2); }
        else if (ev.key === 'ArrowRight') { if (ev.preventDefault) ev.preventDefault(); setWipe(wipePct + 2); }
      });
    }
    const setAbLayout = (mode) => {
      const isSide = mode === 'side';
      setCls(abStage, 'is-side', isSide);
      setCls(byId('abLayoutSplit'), 'active', !isSide);
      setCls(byId('abLayoutSide'), 'active', isSide);
    };
    on('abLayoutSplit', 'click', () => setAbLayout('split'));
    on('abLayoutSide', 'click', () => setAbLayout('side'));
    const pairFps = () => (session.pairs[currentIdx] && session.pairs[currentIdx].fps) || 24;
    const setAudio = (slot) => {
      activeAudio = slot; playerA.muted = slot !== 'A'; playerB.muted = slot !== 'B';
      setCls(byId('audioABtn'), 'active', slot === 'A'); setCls(byId('audioBBtn'), 'active', slot === 'B');
    };
    const syncTime = (t) => {
      const clamped = Math.max(0, t); playerA.currentTime = clamped; playerB.currentTime = clamped;
      if (scrubBar) scrubBar.value = String(clamped);
      if (timeLabel) timeLabel.textContent = fmtTc(clamped, pairFps());
    };
    const renderDefects = (cid, slot) => {
      const box = byId(cid); if (!box) return; box.innerHTML = '';
      for (const tag of session.defect_tags || []) {
        const lbl = document.createElement('label'), cb = document.createElement('input');
        cb.type = 'checkbox'; cb.dataset.slot = slot; cb.dataset.tag = tag;
        lbl.appendChild(cb); lbl.appendChild(document.createTextNode(' ' + (DEFECT_LABELS[tag] || tag.replace(/_/g, ' '))));
        box.appendChild(lbl);
      }
    };
    const picked = (slot) => {
      const c = byId(slot === 'A' ? 'defectsA' : 'defectsB');
      return c && c.querySelectorAll ? Array.from(c.querySelectorAll('input[type=checkbox]:checked')).map((el) => el.dataset.tag) : [];
    };
    const selectPair = (idx) => {
      currentIdx = idx; const pair = session.pairs[idx];
      playerA.src = pair.slot_a_src; playerB.src = pair.slot_b_src; setAudio(activeAudio); setWipe(50);
      if (commitmentBadge) commitmentBadge.textContent = 'Commitment ' + pair.commitment_sha256.slice(0, 12);
      renderDefects('defectsA', 'A'); renderDefects('defectsB', 'B');
    };
    session.pairs.forEach((p, idx) => { const opt = document.createElement('option'); opt.value = String(idx); opt.textContent = p.pair_id; pairSelect.appendChild(opt); });
    pairSelect.addEventListener('change', () => selectPair(Number(pairSelect.value)));
    playerA.addEventListener('loadedmetadata', () => {
      fitAspect(abStage, playerA);
      if (scrubBar && isFinite(playerA.duration)) scrubBar.max = String(playerA.duration);
    });
    playerA.addEventListener('timeupdate', () => {
      if (scrubBar) scrubBar.value = String(playerA.currentTime || 0);
      if (timeLabel) timeLabel.textContent = fmtTc(playerA.currentTime || 0, pairFps());
      if (Math.abs((playerB.currentTime || 0) - (playerA.currentTime || 0)) > 0.08) playerB.currentTime = playerA.currentTime || 0;
    });
    scrubBar.addEventListener('input', () => syncTime(Number(scrubBar.value)));
    const togglePlay = () => {
      const pb = byId('playPauseBtn');
      if (playerA.paused) { if (playerA.play) playerA.play(); if (playerB.play) playerB.play(); if (pb) pb.textContent = 'Pause'; }
      else { if (playerA.pause) playerA.pause(); if (playerB.pause) playerB.pause(); if (pb) pb.textContent = 'Play'; }
    };
    const step = (dir) => { if (playerA.pause) playerA.pause(); if (playerB.pause) playerB.pause(); syncTime((playerA.currentTime || 0) + dir / pairFps()); };
    on('playPauseBtn', 'click', togglePlay); on('stepBackBtn', 'click', () => step(-1)); on('stepFwdBtn', 'click', () => step(1));
    on('audioABtn', 'click', () => setAudio('A')); on('audioBBtn', 'click', () => setAudio('B'));
    abKeyHandler = (ev) => {
      if (ev.key === '1') setAudio('A');
      else if (ev.key === '2') setAudio('B');
      else if (ev.key === ' ') { if (ev.preventDefault) ev.preventDefault(); togglePlay(); }
      else if (ev.key === 'ArrowLeft') step(-1);
      else if (ev.key === 'ArrowRight') step(1);
    };
    const commitVote = (choice) => {
      const pair = session.pairs[currentIdx];
      votesByPair[pair.pair_id] = { pair_id: pair.pair_id, commitment_sha256: pair.commitment_sha256, choice, defect_tags: { A: picked('A'), B: picked('B') }, committed_at: new Date().toISOString() };
      const vals = Object.values(votesByPair); if (abVotesOut) abVotesOut.textContent = JSON.stringify(vals, null, 2);
      if (status) status.textContent = 'Committed ' + pair.pair_id + ' (' + choice + ')';
      const rcEl = byId('railCommit'); if (rcEl) rcEl.textContent = vals.length + '/' + session.pairs.length + ' committed';
    };
    on('voteABtn', 'click', () => commitVote('A')); on('voteTieBtn', 'click', () => commitVote('tie')); on('voteBBtn', 'click', () => commitVote('B'));
    on('exportVotesBtn', 'click', () => {
      const blob = new Blob([JSON.stringify({ session_id: session.session_id, votes: Object.values(votesByPair) }, null, 2)], { type: 'application/json' });
      const link = document.createElement('a'); link.href = URL.createObjectURL(blob); link.download = 'blinded_votes.json'; link.click();
    });
    selectPair(0);
  })().catch(() => startSingleTimeline());
} else startSingleTimeline();"""


@dataclass(frozen=True)
class ABPair:
    """One paired comparison between a pinned baseline cut and a candidate cut."""

    pair_id: str
    baseline_path: str
    candidate_path: str
    baseline_label: str = "v2.3.0"
    candidate_label: str = "v2.4"
    fps: float = 30.0
    asset_id: str | None = None
    stress_tags: tuple[str, ...] = ()


def _validate_safe_rel_path(value: str, *, field_name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise MCPVideoError(
            f"{field_name} must be a non-empty local path", error_type="validation_error", code="invalid_parameter"
        )
    norm = value.strip()
    if (
        norm.startswith(("/", "\\"))
        or "://" in norm
        or norm.startswith("//")
        or "\\" in norm
        or ".." in norm.split("/")
        or any(ord(ch) < 32 for ch in norm)
    ):
        raise MCPVideoError(
            f"{field_name} must be a safe relative local media path", error_type="validation_error", code="unsafe_path"
        )
    return norm


def _commitment_digest(salt: str, pair_id: str, role_a: str, role_b: str) -> str:
    return hashlib.sha256(f"{salt}:{pair_id}:{role_a}:{role_b}".encode()).hexdigest()


def _wilson_ci95(successes: int, total: int) -> tuple[float, float]:
    if total <= 0:
        return (0.0, 0.0)
    z, p = 1.959963984540054, successes / total
    denom = 1.0 + (z * z) / total
    center = (p + (z * z) / (2.0 * total)) / denom
    half = (z * math.sqrt((p * (1.0 - p) + (z * z) / (4.0 * total)) / total)) / denom
    return (round(max(0.0, center - half), 6), round(min(1.0, center + half), 6))


def _exact_sign_test_p(wins: int, losses: int) -> float:
    n = wins + losses
    if n == 0:
        return 1.0
    k = min(wins, losses)
    return round(min(1.0, 2.0 * sum(math.comb(n, i) for i in range(k + 1)) / (2**n)), 6)


def _write_json_atomic(path: Path, payload: Any) -> None:
    encoded = (json.dumps(payload, indent=2, sort_keys=True) + "\n").encode("utf-8")
    with _atomic_artifact(_validate_artifact_path(str(path))) as staged, _open_staged_writer(staged) as stream:
        stream.write(encoded)


def _build_body_html() -> str:
    single = (
        '<section id="singleSection" class="workbench" aria-label="Single-cut review workbench">'
        '<div class="hero-stage-wrap"><div class="kc-bezel hero-stage-bezel">'
        f'<div id="gateFrame" class="gate-frame"><video id="player" playsinline></video>'
        f'<div class="gate-standby" aria-hidden="true">{_STANDBY_APERTURE_HTML}</div>'
        '<div class="transport-dock kc-film kc-film-d3" aria-label="Transport deck">'
        '<button id="playPause" type="button" class="primary icon-btn" title="Play or pause (Space)">Play</button>'
        '<button id="backFrame" type="button" class="icon-btn" aria-label="Step back one frame" title="Previous frame (Left Arrow)">-1f</button>'
        '<button id="forwardFrame" type="button" class="icon-btn" aria-label="Step forward one frame" title="Next frame (Right Arrow)">+1f</button>'
        '<div class="scrub-wrap"><input id="singleScrub" class="kc-range" type="range" min="0" max="100" step="0.0417" value="0" aria-label="Timeline scrubber"/></div>'
        '<span id="singleTimecode" class="tc-readout kc-film-d1">00:00:00:00</span>'
        '<button id="muteBtn" type="button" class="icon-btn" aria-pressed="false" title="Mute or unmute (M)">Mute</button>'
        '<button id="fsBtn" type="button" class="icon-btn" aria-label="Toggle fullscreen" title="Fullscreen (F)">Full</button>'
        "</div></div></div></div>"
        '<div class="telemetry-ribbon" aria-label="Cut metadata and audio stems">'
        '<div class="ribbon-pod kc-film kc-film-d2"><p class="section-label">Gate telemetry</p>'
        '<div class="stat-row"><span class="stat-item"><span class="stat-label">State</span><span class="stat-value" id="gateStateVal">Standby</span></span>'
        '<span class="stat-item"><span class="stat-label">FPS</span><span class="stat-value" id="fpsVal">24</span></span>'
        '<span class="stat-item"><span class="stat-label">Audio</span><span class="stat-value" id="audioBusVal">Track 1</span></span></div></div>'
        '<div class="ribbon-pod kc-film kc-film-d2"><p class="section-label">Audio stems</p><div class="stem-list">'
        '<button id="track1" type="button" class="stem-btn active" aria-pressed="true" title="Switch to Track 1 (1)"><span>Track 1 · Program</span><span id="stem1" class="kc-led is-live" aria-hidden="true"></span></button>'
        '<button id="track2" type="button" class="stem-btn" aria-pressed="false" title="Switch to Track 2 (2)"><span>Track 2 · Alternate</span><span id="stem2" class="kc-led" aria-hidden="true"></span></button></div></div></div>'
        f'<details id="timeline" class="timeline-drawer kc-film kc-film-d2"><summary>Timeline manifest<span id="manifestMeta" class="drawer-meta">Empty</span></summary><pre id="out">{STANDBY_PLACEHOLDER}</pre></details>'
        "</section>"
    )
    ab = (
        '<section id="abSection" class="hidden" aria-label="Blinded A/B comparator">'
        '<div class="ab-toolbar kc-film kc-film-d3">'
        '<div class="rail-group"><label for="pairSelect" class="section-label">Pair</label><select id="pairSelect"></select></div>'
        '<div class="ab-layout-toggle" role="group" aria-label="Comparator layout">'
        '<button id="abLayoutSplit" type="button" class="active">Split</button>'
        '<button id="abLayoutSide" type="button">Side-by-side</button></div>'
        '<span id="commitmentBadge" class="badge">Commitment pending</span></div>'
        '<div class="ab-stage-wrap"><div class="kc-bezel"><div id="abStage" class="ab-stage">'
        '<div class="panel" id="panelA"><span class="ab-corner-tag tag-a" id="labelA">Cut A</span><video id="playerA" playsinline></video></div>'
        '<div class="panel" id="panelB"><span class="ab-corner-tag tag-b" id="labelB">Cut B</span><video id="playerB" playsinline></video></div>'
        '<div id="wipeDivider" class="wipe-divider" role="slider" tabindex="0" aria-label="A/B split-wipe divider" aria-valuemin="0" aria-valuemax="100" aria-valuenow="50"><span class="wipe-knob" aria-hidden="true">↔</span></div>'
        "</div></div></div>"
        '<div class="ab-controls kc-film kc-film-d3">'
        '<button id="playPauseBtn" type="button" class="primary icon-btn" title="Play or pause (Space)">Play</button>'
        '<button id="stepBackBtn" type="button" class="icon-btn" title="Previous frame (Left Arrow)">-1f</button>'
        '<button id="stepFwdBtn" type="button" class="icon-btn" title="Next frame (Right Arrow)">+1f</button>'
        '<div class="scrub-wrap"><input id="scrubBar" class="kc-range" type="range" min="0" max="100" step="0.01" value="0" aria-label="A/B synchronized scrubber"/></div>'
        '<span id="timeLabel" class="tc-readout kc-film-d1">00:00:00:00</span>'
        '<button id="audioABtn" type="button" class="active" title="Listen to Cut A (1)">Audio A</button>'
        '<button id="audioBBtn" type="button" title="Listen to Cut B (2)">Audio B</button></div>'
        '<div class="ab-bottom-grid">'
        '<div class="defects-panel kc-film kc-film-d2"><p class="section-label">Cut A notes</p><div id="defectsA" class="defects-box"></div></div>'
        '<div class="defects-panel kc-film kc-film-d2"><p class="section-label">Cut B notes</p><div id="defectsB" class="defects-box"></div></div></div>'
        '<div class="vote-bar">'
        '<button id="voteABtn" type="button" class="primary vote-primary">Prefer A</button>'
        '<button id="voteBBtn" type="button" class="primary vote-primary">Prefer B</button>'
        '<button id="voteTieBtn" type="button" class="quiet">Tie</button>'
        '<span class="vote-spacer"></span>'
        '<button id="exportVotesBtn" type="button" class="quiet">Export votes</button></div>'
        '<details class="timeline-drawer kc-film kc-film-d2" style="margin-top:0.55rem"><summary>Committed votes</summary><pre id="abVotesOut">[]</pre></details></section>'
    )
    return f"{single}\n{ab}"


def _render_review_html(*, timeline_name: str, session_name: str | None) -> bytes:
    resolved = resolve_active_theme()
    sys_id = resolved["system"] if resolved["system"] in FILM_CHEMISTRY_SYSTEMS else DEFAULT_FILM_CHEMISTRY_SYSTEM
    pol = resolved["resolved_polarity"] if resolved["resolved_polarity"] in ("light", "dark") else "dark"
    pres = DEFAULT_PRESENCE if resolved["presence"] is None else float(resolved["presence"])
    hala = DEFAULT_HALATION if resolved["halation"] is None else float(resolved["halation"])
    solid = bool(resolved["solid"])
    spec = FILM_CHEMISTRY_SYSTEMS[sys_id]
    inspector = build_bath_inspector_html(
        active_system=sys_id, active_polarity=pol, presence=pres, halation=hala, solid=solid
    )
    js_body = (
        _REVIEW_JS.replace("__FILM_THEME_INIT_JS__", build_review_theme_bootstrap_js())
        .replace("__STANDBY_MSG__", json.dumps(STANDBY_PLACEHOLDER))
        .replace("__DEFAULT_TIMELINE__", json.dumps(timeline_name))
        .replace("__DEFAULT_SESSION__", json.dumps(session_name) if session_name is not None else "null")
    )
    doc = (
        f'<!doctype html>\n<html lang="en" data-kc-theme="{sys_id}" data-kc-mode="{pol}" data-kc-solid="{"true" if solid else "false"}">\n'
        '<head>\n<meta charset="utf-8"/>\n<meta name="viewport" content="width=device-width, initial-scale=1"/>\n'
        f"<title>Kinocut review</title>\n<style>\n{build_all_states_css()}\n{_SURFACE_CSS}\n</style>\n</head>\n"
        '<body class="kc-weave">\n<div class="kc-darkroom-plate" aria-hidden="true"></div><div class="kc-film-grain" aria-hidden="true"></div>\n'
        '<main class="shell">\n<header class="topbar kc-film kc-film-d3 kc-collar">'
        f'<div class="brand"><div class="crest-well kc-film-d1">{get_lab_crest_svg(sys_id, 18)}</div>'
        "<h1>Kinocut Review</h1>"
        f'<div class="status-pill kc-film-d1" role="status" aria-live="polite"><span id="topLed" class="kc-led" aria-hidden="true"></span><p id="status">Standby · waiting for cut</p></div></div>'
        f'<div class="topbar-right">{inspector}</div></header>\n'
        f"{_build_body_html()}\n</main>\n"
        '<footer class="bottom-rail kc-film kc-film-d3" aria-label="Session telemetry">\n'
        f'<div class="rail-group"><span id="railLed" class="kc-led" aria-hidden="true"></span><span id="railFormula" class="rail-strong">{spec.chemistry_formula}</span></div>\n'
        f'<div class="rail-group"><span>Density <strong id="railDensity" class="rail-strong rail-mono">{round(pres * 100)}%</strong></span><span class="rail-sep">·</span><span id="railCommit">Single-cut mode</span></div>\n'
        f"</footer>\n<script>\n{js_body}\n</script>\n</body>\n</html>\n"
    )
    return doc.encode("utf-8")


def write_review_surface(output_dir: str, *, timeline_name: str = "timeline.json") -> dict[str, Any]:
    """Write a static hot-reloading review HTML page into output_dir."""
    root = Path(output_dir)
    if not _SAFE_NAME_RE.fullmatch(timeline_name):
        raise MCPVideoError(
            "Expected a relative timeline filename", error_type="validation_error", code="invalid_parameter"
        )
    _validate_artifact_location(str(root), "Review directory")
    html_path = root / "review.html"
    payload = _render_review_html(timeline_name=timeline_name, session_name=None)
    with _atomic_artifact(_validate_artifact_path(str(html_path))) as staged, _open_staged_writer(staged) as stream:
        stream.write(payload)
    return {
        "artifact_kind": "review_surface",
        "html_path": str(html_path.resolve()),
        "timeline_filename": timeline_name,
        "hot_reload_ms": 2000,
        "notes": "Open review.html next to the timeline file; polls every 2s.",
    }


def _build_blinded_pair_records(
    pairs: Sequence[ABPair | dict[str, Any]], salt: str
) -> tuple[list[dict[str, Any]], dict[str, dict[str, Any]]]:
    public_pairs: list[dict[str, Any]] = []
    assignments: dict[str, dict[str, Any]] = {}
    seen_ids: set[str] = set()
    for raw_pair in pairs:
        pair = raw_pair if isinstance(raw_pair, ABPair) else ABPair(**raw_pair)
        if not _SAFE_NAME_RE.fullmatch(pair.pair_id) or pair.pair_id in seen_ids:
            raise MCPVideoError(
                f"Invalid or duplicate pair_id ({rejected_value(pair.pair_id)})",
                error_type="validation_error",
                code="invalid_parameter",
            )
        seen_ids.add(pair.pair_id)
        if pair.fps <= 0 or not math.isfinite(pair.fps):
            raise MCPVideoError(
                "pair.fps must be positive and finite", error_type="validation_error", code="invalid_parameter"
            )
        base_src = _validate_safe_rel_path(pair.baseline_path, field_name="baseline_path")
        cand_src = _validate_safe_rel_path(pair.candidate_path, field_name="candidate_path")
        if secrets.randbelow(2) == 0:
            slot_a_src, slot_b_src, role_a, role_b = base_src, cand_src, "baseline", "candidate"
        else:
            slot_a_src, slot_b_src, role_a, role_b = cand_src, base_src, "candidate", "baseline"
        commitment = _commitment_digest(salt, pair.pair_id, role_a, role_b)
        public_pairs.append(
            {
                "pair_id": pair.pair_id,
                "slot_a_src": slot_a_src,
                "slot_b_src": slot_b_src,
                "fps": float(pair.fps),
                "commitment_sha256": commitment,
                "asset_id": pair.asset_id,
                "stress_tags": list(pair.stress_tags),
            }
        )
        assignments[pair.pair_id] = {
            "A": role_a,
            "B": role_b,
            "baseline_label": pair.baseline_label,
            "candidate_label": pair.candidate_label,
            "commitment_sha256": commitment,
        }
    return public_pairs, assignments


def write_blinded_review_surface(
    output_dir: str,
    *,
    pairs: Sequence[ABPair | dict[str, Any]],
    session_name: str = "blinded_session.json",
    key_name: str = "blinded_key.json",
    timeline_name: str = "timeline.json",
) -> dict[str, Any]:
    """Write a zero-network side-by-side blinded A/B review UI and salted commitment key."""
    if not pairs:
        raise MCPVideoError(
            "At least one A/B pair is required", error_type="validation_error", code="invalid_parameter"
        )
    for name in (session_name, key_name, timeline_name):
        if not _SAFE_NAME_RE.fullmatch(name):
            raise MCPVideoError(
                f"Expected safe relative filename, got {rejected_value(name)}",
                error_type="validation_error",
                code="invalid_parameter",
            )
    root = Path(output_dir)
    _validate_artifact_location(str(root), "Review directory")
    root.mkdir(parents=True, exist_ok=True)
    salt, session_id = secrets.token_hex(16), f"ab_{secrets.token_hex(8)}"
    public_pairs, assignments = _build_blinded_pair_records(pairs, salt)
    session_path, key_path, html_path = root / session_name, root / key_name, root / "review.html"
    _write_json_atomic(
        session_path,
        {"schema_version": 1, "session_id": session_id, "defect_tags": list(DEFECT_TAGS), "pairs": public_pairs},
    )
    _write_json_atomic(
        key_path, {"schema_version": 1, "session_id": session_id, "salt": salt, "assignments": assignments}
    )
    payload = _render_review_html(timeline_name=timeline_name, session_name=session_name)
    with _atomic_artifact(_validate_artifact_path(str(html_path))) as staged, _open_staged_writer(staged) as stream:
        stream.write(payload)
    return {
        "artifact_kind": "blinded_ab_review_surface",
        "session_id": session_id,
        "html_path": str(html_path.resolve()),
        "session_path": str(session_path.resolve()),
        "key_path": str(key_path.resolve()),
        "pair_count": len(public_pairs),
    }


def _load_json_or_obj(source: Any) -> Any:
    return json.loads(Path(source).read_text(encoding="utf-8")) if isinstance(source, (str, Path)) else source


def _unblind_single_vote(
    vote: dict[str, Any],
    assignments: dict[str, dict[str, Any]],
    salt: str,
    seen_pairs: set[str],
    defect_counts: dict[str, dict[str, int]],
) -> tuple[dict[str, Any], str]:
    pair_id = vote.get("pair_id")
    if pair_id not in assignments or pair_id in seen_pairs:
        label = "Duplicate vote for" if pair_id in seen_pairs else "Unknown"
        raise MCPVideoError(
            f"{label} pair_id ({rejected_value(pair_id)})", error_type="validation_error", code="invalid_parameter"
        )
    seen_pairs.add(pair_id)
    meta = assignments[pair_id]
    expected = _commitment_digest(salt, pair_id, meta["A"], meta["B"])
    if vote.get("commitment_sha256") != expected or meta.get("commitment_sha256") != expected:
        raise MCPVideoError(
            f"Commitment verification failed for pair ({rejected_value(pair_id)})",
            error_type="validation_error",
            code="commitment_mismatch",
        )
    choice = vote.get("choice")
    if choice not in {"A", "B", "tie"}:
        raise MCPVideoError(
            f"Invalid vote choice ({rejected_value(choice)})", error_type="validation_error", code="invalid_parameter"
        )
    winner = "tie" if choice == "tie" else meta[choice]
    raw_defects, mapped = vote.get("defect_tags") or {}, {"candidate": [], "baseline": []}
    for slot in ("A", "B"):
        role, tags = meta[slot], [str(tag) for tag in (raw_defects.get(slot) or [])]
        mapped[role] = tags
        for tag in tags:
            defect_counts[role][tag] = defect_counts[role].get(tag, 0) + 1
    return (
        {
            "pair_id": pair_id,
            "blinded_choice": choice,
            "winner": winner,
            "assignment": {"A": meta["A"], "B": meta["B"]},
            "commitment_sha256": expected,
            "defects": mapped,
        },
        winner,
    )


def score_blinded_votes(
    votes_or_path: Sequence[dict[str, Any]] | dict[str, Any] | str | Path,
    key_or_path: dict[str, Any] | str | Path,
) -> dict[str, Any]:
    """Verify salted commitments, unblind votes, and compute paired statistics."""
    raw_votes = _load_json_or_obj(votes_or_path)
    vote_list = raw_votes.get("votes", []) if isinstance(raw_votes, dict) else raw_votes
    if not isinstance(vote_list, list):
        raise MCPVideoError(
            "Votes payload must be a list or {votes: [...]}", error_type="validation_error", code="invalid_parameter"
        )
    key_data = _load_json_or_obj(key_or_path)
    if not isinstance(key_data, dict) or "salt" not in key_data or "assignments" not in key_data:
        raise MCPVideoError(
            "Invalid blinded_key.json structure", error_type="validation_error", code="invalid_parameter"
        )
    counts = {"candidate": 0, "baseline": 0, "tie": 0}
    defect_counts: dict[str, dict[str, int]] = {"candidate": {}, "baseline": {}}
    unblinded: list[dict[str, Any]] = []
    seen: set[str] = set()
    for vote in vote_list:
        rec, winner = _unblind_single_vote(vote, key_data["assignments"], str(key_data["salt"]), seen, defect_counts)
        unblinded.append(rec)
        counts[winner] += 1
    n, cw, bw = len(unblinded), counts["candidate"], counts["baseline"]
    non_tie = cw + bw
    return {
        "schema_version": 1,
        "session_id": key_data.get("session_id"),
        "summary": {
            "n_pairs": n,
            "candidate_wins": cw,
            "baseline_wins": bw,
            "ties": counts["tie"],
            "non_tie_pairs": non_tie,
            "candidate_win_rate": round(cw / n, 6) if n else 0.0,
            "candidate_win_rate_ci95": list(_wilson_ci95(cw, n)),
            "non_tie_win_rate": round(cw / non_tie, 6) if non_tie else None,
            "non_tie_win_rate_ci95": list(_wilson_ci95(cw, non_tie)) if non_tie else None,
            "net_preference": round((cw - bw) / n, 6) if n else 0.0,
            "sign_test_p_value": _exact_sign_test_p(cw, bw),
            "defect_counts": defect_counts,
        },
        "votes": unblinded,
    }


def export_blinded_votes(
    votes_or_path: Sequence[dict[str, Any]] | dict[str, Any] | str | Path,
    key_or_path: dict[str, Any] | str | Path,
    *,
    output_path: str | Path,
) -> dict[str, Any]:
    """Score blinded votes against the salted key and export ``blinded_votes.json`` atomically."""
    report = score_blinded_votes(votes_or_path, key_or_path)
    dest = Path(output_path)
    _validate_artifact_location(str(dest.parent), "Votes directory")
    dest.parent.mkdir(parents=True, exist_ok=True)
    _write_json_atomic(dest, report)
    return {**report, "output_path": str(dest.resolve())}
