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

_ACADEMY_GATE_SVG = (
    '<svg class="gate-reticle-svg" viewBox="0 0 1280 720" fill="none" role="img" aria-label="Open Gate 35mm viewfinder standby">'
    '<defs><pattern id="kcGateGrid" width="64" height="64" patternUnits="userSpaceOnUse">'
    '<path d="M64 0H0V64" stroke="currentColor" stroke-opacity="0.035" stroke-width="0.6"/></pattern></defs>'
    '<rect x="0" y="0" width="1280" height="720" fill="url(#kcGateGrid)"/>'
    '<rect x="28" y="24" width="1224" height="672" stroke="currentColor" stroke-opacity="0.22" stroke-width="0.75"/>'
    '<rect x="28" y="92" width="1224" height="536" stroke="currentColor" stroke-opacity="0.28" stroke-width="0.75" stroke-dasharray="10 8"/>'
    '<rect x="44" y="42" width="1192" height="636" stroke="currentColor" stroke-opacity="0.16" stroke-width="0.75" stroke-dasharray="4 6"/>'
    '<path d="M28 60V24H64M1252 60V24H1216M28 660V696H64M1252 660V696H1216" stroke="currentColor" stroke-opacity="0.66" stroke-width="1.2"/>'
    '<path d="M28 118V92H54M1252 118V92H1226M28 602V628H54M1252 602V628H1226" stroke="currentColor" stroke-opacity="0.45" stroke-width="0.9"/>'
    '<circle cx="640" cy="360" r="38" stroke="currentColor" stroke-opacity="0.28" stroke-width="0.75"/>'
    '<circle cx="640" cy="360" r="10" stroke="currentColor" stroke-opacity="0.45" stroke-width="0.75"/>'
    '<path d="M584 360H624M656 360H696M640 304V344M640 376V416" stroke="currentColor" stroke-opacity="0.42" stroke-width="0.75"/>'
    '<circle cx="640" cy="360" r="1.8" fill="currentColor" fill-opacity="0.78"/>'
    '<g transform="translate(598 656)">'
    '<rect x="0" y="0" width="22" height="4" rx="1" fill="#5ec8c8" fill-opacity="0.82"/>'
    '<rect x="30" y="0" width="22" height="4" rx="1" fill="#e5cfa0" fill-opacity="0.82"/>'
    '<rect x="60" y="0" width="22" height="4" rx="1" fill="#e6485e" fill-opacity="0.78"/></g>'
    '<g font-family="ui-monospace, SFMono-Regular, Menlo, monospace" font-size="11" letter-spacing="2.2" fill="currentColor">'
    '<text x="46" y="54" fill-opacity="0.62">OPEN GATE · 35MM REFERENCE</text>'
    '<text x="1234" y="54" text-anchor="end" fill-opacity="0.46">2.39:1 SCOPE · 1.85:1 FLAT</text>'
    '<text x="46" y="680" fill-opacity="0.44">STANDBY · NO SIGNAL</text>'
    '<text x="1234" y="680" text-anchor="end" fill-opacity="0.68" id="gateFrameSvgText">FRAME 000000</text></g></svg>'
)

_SURFACE_CSS = """[data-kc-theme="silver-halide"][data-kc-mode="dark"]{--kc-bg-void:#070a0e;--kc-depth-tint-rgb:13 20 28;--kc-depth-tint-rgb-2:10 16 23;--kc-text:#f2f6fa;--kc-muted:#ccd6e2;--kc-dim:#aab8c8;--kc-accent:#b8dced;--kc-accent-rgb:184 220 237;--kc-action:#162834;--kc-action-ink:#f2f6fa;--kc-line:rgba(184,220,237,.16);--kc-line-strong:rgba(184,220,237,.30);--kc-plate-base:#070a0e;--kc-plate-cones:radial-gradient(ellipse 72% 48% at 16% 12%,rgba(120,194,228,.26),transparent 62%),radial-gradient(ellipse 64% 46% at 86% 80%,rgba(184,220,237,.18),transparent 60%),linear-gradient(128deg,transparent 14%,rgba(114,178,214,.14) 42%,rgba(212,236,250,.11) 52%,transparent 80%)}
[data-kc-theme="silver-halide"][data-kc-mode="light"]{--kc-bg-void:#f2f5f8;--kc-depth-tint-rgb:247 249 251;--kc-depth-tint-rgb-2:237 242 246;--kc-text:#0b1016;--kc-muted:#24313f;--kc-dim:#3c4b5c;--kc-accent:#164e63;--kc-accent-rgb:22 78 99;--kc-action:#164e63;--kc-action-ink:#f4f8fa;--kc-line:rgba(22,78,99,.16);--kc-line-strong:rgba(22,78,99,.30);--kc-plate-base:#f2f5f8;--kc-plate-cones:radial-gradient(ellipse 72% 48% at 16% 12%,rgba(112,184,214,.28),transparent 62%),radial-gradient(ellipse 64% 46% at 86% 80%,rgba(166,206,224,.30),transparent 60%)}
[data-kc-theme="ecn2-bath"][data-kc-mode="dark"]{--kc-bg-void:#07090e;--kc-depth-tint-rgb:13 17 26;--kc-depth-tint-rgb-2:10 13 21;--kc-text:#f4f6fa;--kc-muted:#cdd5e2;--kc-dim:#abb5c6;--kc-accent:#e5cfa0;--kc-accent-rgb:229 207 160;--kc-action:#1b2630;--kc-action-ink:#f4f6fa;--kc-line:rgba(229,207,160,.16);--kc-line-strong:rgba(229,207,160,.30);--kc-plate-base:#07090e;--kc-plate-cones:radial-gradient(ellipse 72% 48% at 16% 14%,rgba(72,202,208,.26),transparent 60%),radial-gradient(ellipse 64% 46% at 86% 78%,rgba(112,92,218,.22),transparent 60%),linear-gradient(146deg,transparent 10%,rgba(94,200,200,.18) 38%,rgba(124,96,224,.14) 52%,rgba(229,207,160,.14) 64%,transparent 84%)}
[data-kc-theme="ecn2-bath"][data-kc-mode="light"]{--kc-bg-void:#f5f6f4;--kc-depth-tint-rgb:250 251 249;--kc-depth-tint-rgb-2:238 240 237;--kc-text:#0c1015;--kc-muted:#26303b;--kc-dim:#3f4a57;--kc-accent:#154f57;--kc-accent-rgb:21 79 87;--kc-action:#154f57;--kc-action-ink:#f7faf9;--kc-line:rgba(21,79,87,.16);--kc-line-strong:rgba(21,79,87,.30);--kc-plate-base:#f5f6f4;--kc-plate-cones:radial-gradient(ellipse 72% 48% at 16% 14%,rgba(84,182,188,.24),transparent 60%),radial-gradient(ellipse 64% 46% at 86% 78%,rgba(126,120,198,.16),transparent 60%)}
[data-kc-theme="safelight-fixer"][data-kc-mode="dark"]{--kc-bg-void:#06070a;--kc-depth-tint-rgb:14 16 22;--kc-depth-tint-rgb-2:10 11 16;--kc-text:#f4f5f8;--kc-muted:#cfd3dc;--kc-dim:#adb3c0;--kc-accent:#e6485e;--kc-accent-rgb:230 72 94;--kc-action:#261217;--kc-action-ink:#f8f2f3;--kc-line:rgba(230,72,94,.18);--kc-line-strong:rgba(230,72,94,.34);--kc-plate-base:#06070a;--kc-plate-cones:radial-gradient(ellipse 72% 50% at 86% 12%,rgba(230,56,84,.28),transparent 60%),radial-gradient(ellipse 64% 46% at 14% 84%,rgba(72,178,196,.20),transparent 60%),linear-gradient(124deg,transparent 14%,rgba(230,72,94,.16) 40%,rgba(90,180,196,.14) 56%,transparent 80%)}
[data-kc-theme="safelight-fixer"][data-kc-mode="light"]{--kc-bg-void:#f5f5f7;--kc-depth-tint-rgb:250 250 253;--kc-depth-tint-rgb-2:237 237 241;--kc-text:#0c0b10;--kc-muted:#2a2833;--kc-dim:#43404f;--kc-accent:#991b32;--kc-accent-rgb:153 27 50;--kc-action:#991b32;--kc-action-ink:#faf5f6;--kc-line:rgba(153,27,50,.16);--kc-line-strong:rgba(153,27,50,.30);--kc-plate-base:#f5f5f7;--kc-plate-cones:radial-gradient(ellipse 72% 50% at 86% 12%,rgba(196,56,82,.22),transparent 60%),radial-gradient(ellipse 64% 46% at 14% 84%,rgba(38,108,122,.18),transparent 60%)}
*{box-sizing:border-box} html,body{max-width:100%;overflow-x:hidden}
body{margin:0;padding:.55rem 1rem 2.45rem;min-height:100vh;background-color:var(--kc-bg-void);color:var(--kc-text);font:.88rem/1.42 var(--kc-font-body)}
.kc-bezel{background:transparent!important;padding:3px!important;border-radius:calc(var(--kc-radius) + 3px);box-shadow:0 16px 40px rgba(0,0,0,.38),inset 0 0 0 1px var(--kc-line)!important}
.kc-film,.kc-film-d2,.kc-film-surface{--kc-depth-alpha:clamp(.16,calc(.14 + .20 * var(--kc-presence)),.44);background:linear-gradient(180deg,rgb(var(--kc-depth-tint-rgb)/var(--kc-depth-alpha)),rgb(var(--kc-depth-tint-rgb-2)/max(.12,calc(var(--kc-depth-alpha) - .04))))!important;backdrop-filter:blur(18px) saturate(172%)!important;-webkit-backdrop-filter:blur(18px) saturate(172%)!important;box-shadow:inset 0 1px 0 rgba(255,255,255,.20),inset 0 -1px 0 rgba(0,0,0,.36)!important}
.kc-film-d1{--kc-depth-alpha:clamp(.10,calc(.08 + .14 * var(--kc-presence)),.28);background:rgb(var(--kc-depth-tint-rgb-2)/var(--kc-depth-alpha))!important;backdrop-filter:blur(12px) saturate(160%)!important;-webkit-backdrop-filter:blur(12px) saturate(160%)!important}
.kc-film-d3{--kc-depth-alpha:clamp(.20,calc(.18 + .24 * var(--kc-presence)),.52);background:linear-gradient(180deg,rgb(var(--kc-depth-tint-rgb)/var(--kc-depth-alpha)),rgb(var(--kc-depth-tint-rgb-2)/max(.16,calc(var(--kc-depth-alpha) - .04))))!important;backdrop-filter:blur(22px) saturate(178%)!important;-webkit-backdrop-filter:blur(22px) saturate(178%)!important}
.kc-film-d4{--kc-depth-alpha:clamp(.36,calc(.34 + .28 * var(--kc-presence)),.72);backdrop-filter:blur(24px) saturate(185%)!important;-webkit-backdrop-filter:blur(24px) saturate(185%)!important}
[data-kc-mode="light"] .kc-film-d4,[data-kc-mode="light"] .kc-inspector-popover .kc-film-d4{background:linear-gradient(142deg,rgb(var(--kc-depth-tint-rgb)/.86),rgb(var(--kc-depth-tint-rgb-2)/.82))!important;backdrop-filter:blur(36px) saturate(190%)!important;-webkit-backdrop-filter:blur(36px) saturate(190%)!important}
.shell{position:relative;z-index:2;max-width:1440px;margin:0 auto;display:flex;flex-direction:column;gap:.55rem;min-width:0}
.topbar-bezel{z-index:30} .topbar{position:relative;height:46px;padding:0 .75rem;display:flex;align-items:center;justify-content:space-between;gap:.65rem;overflow:visible}
.brand{display:flex;align-items:center;gap:.55rem;min-width:0} .crest-well{width:28px;height:28px;flex:0 0 28px;display:grid;place-items:center;border-radius:var(--kc-radius-sm);color:var(--kc-accent);box-shadow:inset 0 1px 0 rgba(255,255,255,.18),inset 0 0 0 1px var(--kc-line)}
h1{margin:0;font:600 .86rem/1 var(--kc-font-mono);letter-spacing:.12em;text-transform:uppercase;color:var(--kc-text);white-space:nowrap}
.topbar-right{display:flex;align-items:center;gap:.5rem;min-width:0} .status-pill{display:inline-flex;align-items:center;gap:.4rem;padding:.24rem .55rem;border-radius:var(--kc-radius-sm);font:.72rem/1.15 var(--kc-font-mono);color:var(--kc-muted);box-shadow:inset 0 0 0 1px var(--kc-line);max-width:340px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
#status{margin:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap} .kc-led{width:5px;height:5px;flex:0 0 5px;border-radius:50%;background:var(--kc-dim);transition:background 200ms var(--kc-ease-out),box-shadow 200ms var(--kc-ease-out)}
.kc-led.is-live{background:var(--kc-accent);box-shadow:0 0 8px var(--kc-accent)} .kc-led.is-err{background:var(--kc-err-fg);box-shadow:0 0 8px var(--kc-err-fg)}
.kc-inspector-trigger{min-height:30px;padding:.22rem .55rem;background:rgb(var(--kc-depth-tint-rgb-2)/.28);border:1px solid var(--kc-line-strong);font:.72rem var(--kc-font-mono)}
.workbench{display:flex;flex-direction:column;gap:.55rem;min-width:0} .hero-stage-wrap{position:relative;width:100%;min-width:0}
.hero-stage-wrap::before{content:"";position:absolute;inset:-14px 4% -10px;z-index:0;pointer-events:none;border-radius:28px;background:radial-gradient(ellipse 68% 58% at 50% 48%,rgba(var(--kc-accent-rgb),.18),transparent 72%);filter:blur(26px);opacity:calc(.35 + .55 * var(--kc-halation))}
.hero-stage-bezel{position:relative;z-index:1;width:100%}
.gate-frame{position:relative;aspect-ratio:16/9;width:100%;max-height:min(68vh,720px);margin:0 auto;border-radius:var(--kc-radius);overflow:hidden;background:#040609;box-shadow:inset 0 0 0 1px rgba(255,255,255,.08)}
.gate-frame video{position:relative;z-index:1;display:block;width:100%;height:100%;object-fit:contain;background:transparent} .gate-frame:not(.has-media) video{opacity:0;pointer-events:none}
.gate-standby{position:absolute;inset:0;z-index:2;display:flex;align-items:center;justify-content:center;color:var(--kc-text);background:radial-gradient(ellipse 76% 66% at 50% 48%,rgba(14,18,26,.78),rgba(4,6,9,.96) 84%);pointer-events:none;transition:opacity 220ms var(--kc-ease-out)}
.gate-frame.has-media .gate-standby{opacity:0;visibility:hidden} .gate-reticle-svg{width:100%;height:100%;display:block}
.transport-pod{padding:.42rem .7rem;display:flex;flex-wrap:wrap;align-items:center;gap:.45rem;min-width:0}
button,select{min-height:32px;padding:.28rem .62rem;border-radius:var(--kc-radius-sm);border:1px solid var(--kc-line-strong);background:rgb(var(--kc-depth-tint-rgb)/.26);color:var(--kc-text);font:500 .78rem/1.15 var(--kc-font-body);cursor:pointer;backdrop-filter:blur(14px) saturate(160%);-webkit-backdrop-filter:blur(14px) saturate(160%);box-shadow:inset 0 1px 0 rgba(255,255,255,.18);transition:border-color 150ms var(--kc-ease-out),background 150ms var(--kc-ease-out),transform 120ms var(--kc-ease-out)}
button:hover{border-color:var(--kc-accent);background:rgba(var(--kc-accent-rgb),.14)} button:active{transform:translateY(1px)}
button.primary,button.active{border-color:var(--kc-accent);background:linear-gradient(180deg,rgba(var(--kc-accent-rgb),.22),rgba(var(--kc-accent-rgb),.09));color:var(--kc-text);font-weight:600;box-shadow:inset 0 1px 0 rgba(255,255,255,.26),0 0 14px rgba(var(--kc-accent-rgb),.14)}
button.primary:hover,button.active:hover{background:linear-gradient(180deg,rgba(var(--kc-accent-rgb),.30),rgba(var(--kc-accent-rgb),.15))}
button:focus-visible,select:focus-visible,input:focus-visible,summary:focus-visible{outline:2px solid var(--kc-accent);outline-offset:2px}
.tc-readout{font:600 .76rem/1 var(--kc-font-mono);font-variant-numeric:tabular-nums;color:var(--kc-text);padding:.32rem .5rem;border-radius:var(--kc-radius-sm);box-shadow:inset 0 0 0 1px var(--kc-line);min-width:6.2rem;text-align:center}
.scrub-wrap{flex:1 1 200px;min-width:120px;display:flex;align-items:center} .badge{font:.68rem/1.15 var(--kc-font-mono);padding:.2rem .44rem;border-radius:var(--kc-radius-sm);color:var(--kc-muted);box-shadow:inset 0 0 0 1px var(--kc-line);font-variant-numeric:tabular-nums;white-space:nowrap}
.telemetry-ribbon{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:.55rem;min-width:0;align-items:stretch}
.ribbon-pod{padding:.48rem .7rem;display:flex;flex-direction:column;gap:.35rem;justify-content:center;min-width:0;height:100%}
.card-kicker{font:600 .62rem/1.1 var(--kc-font-mono);letter-spacing:.12em;text-transform:uppercase;color:var(--kc-dim);margin:0}
.stat-row{display:flex;flex-wrap:wrap;align-items:center;gap:.55rem .9rem} .stat-item{display:flex;align-items:baseline;gap:.35rem;min-width:0}
.stat-label{font:.62rem/1 var(--kc-font-mono);text-transform:uppercase;color:var(--kc-dim);margin:0} .stat-value{font:600 .76rem/1.1 var(--kc-font-mono);font-variant-numeric:tabular-nums;color:var(--kc-text);margin:0}
.stem-list{display:flex;flex-wrap:wrap;gap:.45rem} .stem-row{flex:1 1 120px;display:flex;align-items:center;justify-content:space-between;gap:.45rem;padding:.3rem .5rem;border-radius:var(--kc-radius-sm);box-shadow:inset 0 0 0 1px var(--kc-line)}
.stem-name{font:600 .7rem var(--kc-font-mono);color:var(--kc-muted)} .timeline-drawer{border-radius:var(--kc-radius);overflow:hidden;min-width:0;height:100%}
.timeline-drawer>summary{min-height:36px;padding:.45rem .7rem;display:flex;align-items:center;justify-content:space-between;cursor:pointer;font:600 .68rem/1.1 var(--kc-font-mono);letter-spacing:.1em;text-transform:uppercase;color:var(--kc-muted);list-style:none}
.timeline-drawer>summary::-webkit-details-marker{display:none} .timeline-drawer>summary::after{content:"+";color:var(--kc-accent);font-size:.9rem} .timeline-drawer[open]>summary::after{content:"\\2212"}
pre{margin:0;padding:.65rem;max-height:200px;overflow:auto;background:rgba(4,6,10,.55);color:var(--kc-text);border-top:1px solid var(--kc-line);font:.72rem/1.44 var(--kc-font-mono);overflow-wrap:anywhere;white-space:pre-wrap}
.hidden{display:none!important} .ab-toolbar{padding:.38rem .7rem;display:flex;flex-wrap:wrap;align-items:center;justify-content:space-between;gap:.55rem}
.ab-grid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:.6rem;margin-top:.5rem}
.panel{padding:.55rem;position:relative;min-width:0} .panel-head{display:flex;align-items:center;justify-content:space-between;gap:.45rem}
.panel video{display:block;width:100%;aspect-ratio:16/9;max-height:min(54vh,490px);object-fit:contain;margin-top:.35rem;background:#040609;border-radius:var(--kc-radius-sm);box-shadow:inset 0 0 0 1px rgba(255,255,255,.08)}
.defects-box{display:flex;flex-wrap:wrap;gap:.28rem;margin-top:.38rem;font:.66rem var(--kc-font-mono);color:var(--kc-muted)}
.defects-box label{display:inline-flex;align-items:center;gap:.25rem;min-height:24px;padding:.14rem .4rem;border-radius:var(--kc-radius-sm);box-shadow:inset 0 0 0 1px var(--kc-line);cursor:pointer;background:rgb(var(--kc-depth-tint-rgb-2)/.22)}
.ab-controls{display:flex;flex-wrap:wrap;gap:.4rem;align-items:center;padding:.4rem .65rem} .vote-bar{display:flex;flex-wrap:wrap;gap:.4rem;align-items:center;margin-top:.45rem}
.bottom-rail{position:fixed;left:0;right:0;bottom:0;z-index:25;height:28px;padding:0 1rem;border-top:1px solid var(--kc-line-strong);display:flex;align-items:center;justify-content:space-between;gap:.6rem;font:.66rem/1 var(--kc-font-mono);font-variant-numeric:tabular-nums;color:var(--kc-muted)}
.rail-group{display:inline-flex;align-items:center;gap:.45rem;min-width:0;white-space:nowrap} .rail-sep{color:var(--kc-dim)} .rail-strong{color:var(--kc-text);font-weight:600}
[data-kc-solid="true"] .kc-bezel{background:var(--kc-surface-1)!important;box-shadow:0 0 0 1px var(--kc-line-strong)!important}
@media (max-width:980px){.telemetry-ribbon,.ab-grid{grid-template-columns:minmax(0,1fr)}} @media (max-width:600px){body{padding:.45rem .45rem 3.2rem}.topbar{height:auto;padding:.45rem .6rem;flex-wrap:wrap}.bottom-rail{height:auto;padding:.35rem .55rem;flex-wrap:wrap;font-size:.62rem}}
@media (prefers-reduced-transparency:reduce){.gate-standby,.bottom-rail,.kc-film,.kc-film-d1,.kc-film-d2,.kc-film-d3,.kc-film-d4{background:Canvas!important;color:CanvasText!important;border-color:CanvasText}} @media (forced-colors:active){.kc-led.is-live,.kc-led.is-err{box-shadow:none!important;border:1px solid CanvasText}.status-pill,.badge,.stem-row,.tc-readout{border:1px solid CanvasText;box-shadow:none}}"""

_REVIEW_JS = """const params = new URLSearchParams(location.search); __FILM_THEME_INIT_JS__
const FORMULAS = {'silver-halide':'AgBr · Gelatin-Silver · Na₂SeO₃','ecn2-bath':'500T · Dichroic · Champagne / Cyan','safelight-fixer':'650nm Ortho · Thiosulfate Quartz'}; const STANDBY_MSG = __STANDBY_MSG__;
const safeFilename = (v) => (v && /^[a-z0-9]/i.test(v) && !/[^a-z0-9._-]/i.test(v) ? v : null);
const byId = (id) => (typeof document !== 'undefined' && typeof document.getElementById === 'function' ? document.getElementById(id) : null);
const setCls = (el, cls, on) => { if (el && el.classList && typeof el.classList.toggle === 'function') el.classList.toggle(cls, on); }; function fmtTc(sec, fps) {
const s = Number.isFinite(sec) && sec > 0 ? sec : 0, f = Number.isFinite(fps) && fps > 0 ? fps : 30, w = Math.floor(s);
return [Math.floor(w / 3600), Math.floor((w % 3600) / 60), w % 60, Math.floor((s - w) * f)].map((n) => String(n).padStart(2, '0')).join(':'); } function syncRailTheme() {
const root = typeof document !== 'undefined' && document.documentElement; const sys = (root && root.dataset && root.dataset.kcTheme) || 'safelight-fixer';
const rf = byId('railFormula'); if (rf) rf.textContent = FORMULAS[sys] || sys; const rd = byId('railDensity'), pSl = byId('kcPresenceSlider');
if (rd) rd.textContent = pSl ? Math.round(Number(pSl.value || 0.68) * 100) + '%' : '68%'; } function setGateState(label, live, isErr) { const gs = byId('gateStateVal'); if (gs) gs.textContent = label;
[byId('topLed'), byId('railLed')].forEach((led) => { setCls(led, 'is-live', !!live); setCls(led, 'is-err', !!isErr); }); } function enterStandby() {
if (status) status.textContent = 'Darkroom Gate · Standby'; if (out && !loadedOnce) out.textContent = STANDBY_MSG; setGateState('Standby', false, false); }
const timelineUrl = safeFilename(params.get('timeline')) || __DEFAULT_TIMELINE__; const mediaUrl = safeFilename(params.get('media'));
const sessionUrl = safeFilename(params.get('session')) || __DEFAULT_SESSION__; const status = byId('status'), out = byId('out'), player = byId('player'), gateFrame = byId('gateFrame');
let pollTimer = null, abActive = false, loadedOnce = false, lastTimelineRaw = ''; const markHasMedia = () => setCls(gateFrame, 'has-media', true);
if (mediaUrl && player) { player.src = mediaUrl; markHasMedia(); } syncRailTheme(); if (typeof document !== 'undefined' && typeof document.addEventListener === 'function') {
document.addEventListener('click', syncRailTheme); document.addEventListener('input', syncRailTheme); } function setSingleBus(n) {
setCls(byId('track1'), 'active', n === 1); setCls(byId('track2'), 'active', n === 2); setCls(byId('stem1'), 'is-live', n === 1); setCls(byId('stem2'), 'is-live', n === 2);
const busEl = byId('audioBusVal'); if (busEl) busEl.textContent = 'Track ' + n; if (player && player.audioTracks && typeof player.audioTracks.length === 'number') {
for (let i = 0; i < player.audioTracks.length; i++) player.audioTracks[i].enabled = i === n - 1; } } function updateSingleTc() { if (!player) return;
const t = player.currentTime || 0, tc = fmtTc(t, 30), frame = String(Math.floor(t * 30)).padStart(6, '0'); const stc = byId('singleTimecode'); if (stc) stc.textContent = tc;
const tcv = byId('tcVal'); if (tcv) tcv.textContent = tc; const rtc = byId('railTc'); if (rtc) rtc.textContent = tc + ' · F' + frame;
const gft = byId('gateFrameSvgText'); if (gft) gft.textContent = 'FRAME ' + frame; const scrub = byId('singleScrub'); if (scrub) scrub.value = String(t); }
if (player && typeof player.addEventListener === 'function') { player.addEventListener('loadeddata', () => { markHasMedia(); setGateState('Media Ready', true, false); updateSingleTc(); });
player.addEventListener('loadedmetadata', () => { const sc = byId('singleScrub'); if (sc && Number.isFinite(player.duration)) sc.max = String(player.duration); updateSingleTc(); });
player.addEventListener('play', () => { markHasMedia(); setGateState('Playing', true, false); });
player.addEventListener('pause', () => { if (loadedOnce || mediaUrl) setGateState('Paused', false, false); }); player.addEventListener('timeupdate', updateSingleTc); }
const on = (id, ev, fn) => { const el = byId(id); if (el && el.addEventListener) el.addEventListener(ev, fn); }; if (player) {
on('playPause', 'click', () => (player.paused ? player.play && player.play() : player.pause && player.pause()));
on('backFrame', 'click', () => { if (player.pause) player.pause(); player.currentTime = Math.max(0, (player.currentTime || 0) - 1 / 30); updateSingleTc(); });
on('forwardFrame', 'click', () => { if (player.pause) player.pause(); player.currentTime = (player.currentTime || 0) + 1 / 30; updateSingleTc(); });
on('singleScrub', 'input', () => { const sc = byId('singleScrub'); player.currentTime = Math.max(0, Number((sc && sc.value) || 0)); updateSingleTc(); }); }
on('track1', 'click', () => setSingleBus(1)); on('track2', 'click', () => setSingleBus(2)); async function load() { if (abActive) return;
if (typeof location !== 'undefined' && location.protocol === 'file:') { enterStandby(); return; } try { const res = await fetch(timelineUrl + '?t=' + Date.now(), { cache: 'no-store' });
if (abActive) return; if (res && res.ok === false) { if (res.status === 404 && !loadedOnce) { enterStandby(); return; }
if (status) status.textContent = 'Timeline HTTP ' + res.status + ' — check server logs.'; setGateState('HTTP ' + res.status, false, true); return; }
const raw = res && typeof res.text === 'function' ? await res.text() : JSON.stringify(await res.json()); if (abActive) return; if (raw === lastTimelineRaw && loadedOnce) return;
const data = JSON.parse(raw); lastTimelineRaw = raw; loadedOnce = true; if (out) out.textContent = JSON.stringify(data, null, 2);
if (status) status.textContent = 'Loaded ' + timelineUrl + ' @ ' + new Date().toISOString(); setGateState('Active', true, false); } catch (e) { if (abActive) return;
if (e && e.name === 'SyntaxError') { if (status) status.textContent = 'Invalid timeline JSON in ' + timelineUrl; setGateState('JSON Error', false, true); } else if (!loadedOnce) enterStandby(); } }
function startSingleTimeline() { if (abActive) return; if (typeof location !== 'undefined' && location.protocol === 'file:') { enterStandby(); return; } load(); pollTimer = setInterval(load, 2000); }
if (typeof window !== 'undefined' && typeof document.addEventListener === 'function' && sessionUrl) { (async function initBlindedAB() {
const singleSection = byId('singleSection'), abSection = byId('abSection'), pairSelect = byId('pairSelect'); const playerA = byId('playerA'), playerB = byId('playerB'), scrubBar = byId('scrubBar');
const timeLabel = byId('timeLabel'), commitmentBadge = byId('commitmentBadge'), abVotesOut = byId('abVotesOut'); if (!abSection || !playerA || !playerB) { startSingleTimeline(); return; }
let session = null; try { const res = await fetch(sessionUrl + '?t=' + Date.now(), { cache: 'no-store' }); if (res && res.ok === false) { startSingleTimeline(); return; } session = await res.json();
} catch (_) { startSingleTimeline(); return; } if (!session || !Array.isArray(session.pairs) || session.pairs.length === 0) { startSingleTimeline(); return; } abActive = true;
if (pollTimer !== null && typeof clearInterval === 'function') { clearInterval(pollTimer); pollTimer = null; }
if (status) status.textContent = 'Blinded A/B review (' + session.pairs.length + ' pair' + (session.pairs.length === 1 ? '' : 's') + ')'; setGateState('Blinded A/B', true, false);
const rc = byId('railCommit'); if (rc) rc.textContent = '0/' + session.pairs.length + ' committed'; setCls(singleSection, 'hidden', true); setCls(abSection, 'hidden', false);
let activeAudio = 'A', currentIdx = 0; const votesByPair = {}; const setAudio = (slot) => { activeAudio = slot; playerA.muted = slot !== 'A'; playerB.muted = slot !== 'B';
setCls(byId('audioABtn'), 'active', slot === 'A'); setCls(byId('audioBBtn'), 'active', slot === 'B'); setCls(byId('panelA'), 'kc-live', slot === 'A'); setCls(byId('panelB'), 'kc-live', slot === 'B');
const busEl = byId('audioBusVal'); if (busEl) busEl.textContent = 'Audio ' + slot; }; const syncTime = (t) => {
const clamped = Math.max(0, t); playerA.currentTime = clamped; playerB.currentTime = clamped; if (scrubBar) scrubBar.value = String(clamped);
if (timeLabel) timeLabel.textContent = clamped.toFixed(2) + 's'; const rtc = byId('railTc');
if (rtc) { const fps = (session.pairs[currentIdx] && session.pairs[currentIdx].fps) || 30; rtc.textContent = fmtTc(clamped, fps) + ' · F' + String(Math.floor(clamped * fps)).padStart(6, '0'); } };
const renderDefects = (cid, slot) => { const box = byId(cid); if (!box) return; box.innerHTML = ''; for (const tag of session.defect_tags || []) {
const lbl = document.createElement('label'), cb = document.createElement('input'); cb.type = 'checkbox'; cb.dataset.slot = slot; cb.dataset.tag = tag;
lbl.appendChild(cb); lbl.appendChild(document.createTextNode(' ' + tag)); box.appendChild(lbl); } };
const picked = (slot) => { const c = byId(slot === 'A' ? 'defectsA' : 'defectsB'); return c && c.querySelectorAll ? Array.from(c.querySelectorAll('input[type=checkbox]:checked')).map((el) => el.dataset.tag) : []; };
const selectPair = (idx) => { currentIdx = idx; const pair = session.pairs[idx]; playerA.src = pair.slot_a_src; playerB.src = pair.slot_b_src; setAudio(activeAudio);
if (commitmentBadge) commitmentBadge.textContent = 'Commitment: ' + pair.commitment_sha256.slice(0, 12); renderDefects('defectsA', 'A'); renderDefects('defectsB', 'B'); };
session.pairs.forEach((p, idx) => { const opt = document.createElement('option'); opt.value = String(idx); opt.textContent = p.pair_id; pairSelect.appendChild(opt); });
pairSelect.addEventListener('change', () => selectPair(Number(pairSelect.value)));
playerA.addEventListener('loadedmetadata', () => { if (scrubBar && isFinite(playerA.duration)) scrubBar.max = String(playerA.duration); }); playerA.addEventListener('timeupdate', () => {
if (scrubBar) scrubBar.value = String(playerA.currentTime || 0); if (timeLabel) timeLabel.textContent = (playerA.currentTime || 0).toFixed(2) + 's';
if (Math.abs((playerB.currentTime || 0) - (playerA.currentTime || 0)) > 0.08) playerB.currentTime = playerA.currentTime || 0; });
scrubBar.addEventListener('input', () => syncTime(Number(scrubBar.value))); const stepSize = () => 1.0 / ((session.pairs[currentIdx] && session.pairs[currentIdx].fps) || 30);
const togglePlay = () => { if (playerA.paused) { playerA.play(); playerB.play(); } else { playerA.pause(); playerB.pause(); } };
const step = (dir) => { playerA.pause(); playerB.pause(); syncTime((playerA.currentTime || 0) + dir * stepSize()); };
on('playPauseBtn', 'click', togglePlay); on('stepBackBtn', 'click', () => step(-1)); on('stepFwdBtn', 'click', () => step(1));
on('audioABtn', 'click', () => setAudio('A')); on('audioBBtn', 'click', () => setAudio('B')); document.addEventListener('keydown', (ev) => {
const tag = ev.target && ev.target.tagName ? ev.target.tagName.toLowerCase() : ''; if (tag === 'input' || tag === 'textarea' || tag === 'select') return;
if (ev.key === '1') setAudio('A'); else if (ev.key === '2') setAudio('B'); else if (ev.key === ' ') { if (ev.preventDefault) ev.preventDefault(); togglePlay(); }
else if (ev.key === 'ArrowLeft') step(-1); else if (ev.key === 'ArrowRight') step(1); }); const commitVote = (choice) => { const pair = session.pairs[currentIdx];
votesByPair[pair.pair_id] = { pair_id: pair.pair_id, commitment_sha256: pair.commitment_sha256, choice, defect_tags: { A: picked('A'), B: picked('B') }, committed_at: new Date().toISOString() };
const vals = Object.values(votesByPair); if (abVotesOut) abVotesOut.textContent = JSON.stringify(vals, null, 2);
if (status) status.textContent = 'Committed blinded vote for ' + pair.pair_id + ' (' + choice + ')';
const rcEl = byId('railCommit'); if (rcEl) rcEl.textContent = vals.length + '/' + session.pairs.length + ' committed'; };
on('voteABtn', 'click', () => commitVote('A')); on('voteTieBtn', 'click', () => commitVote('tie')); on('voteBBtn', 'click', () => commitVote('B')); on('exportVotesBtn', 'click', () => {
const blob = new Blob([JSON.stringify({ session_id: session.session_id, votes: Object.values(votesByPair) }, null, 2)], { type: 'application/json' });
const link = document.createElement('a'); link.href = URL.createObjectURL(blob); link.download = 'blinded_votes.json'; link.click(); }); selectPair(0); })().catch(() => startSingleTimeline());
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
        '<section id="singleSection" class="workbench" aria-label="Single-cut hero cinema theatre">'
        '<div class="hero-stage-wrap"><div class="kc-bezel hero-stage-bezel">'
        f'<div id="gateFrame" class="gate-frame"><video id="player" controls playsinline></video>'
        f'<div class="gate-standby" aria-hidden="true">{_ACADEMY_GATE_SVG}</div></div></div></div>'
        '<div class="kc-bezel"><div class="transport-pod kc-film kc-film-d3" aria-label="Transport deck">'
        '<button id="playPause" type="button" class="primary">Play / Pause</button>'
        '<button id="backFrame" type="button" aria-label="Step back one frame">-1f</button>'
        '<button id="forwardFrame" type="button" aria-label="Step forward one frame">+1f</button>'
        '<div class="scrub-wrap"><input id="singleScrub" class="kc-range" type="range" min="0" max="100" step="0.033" value="0" aria-label="Timeline scrubber"/></div>'
        '<span id="singleTimecode" class="tc-readout kc-film-d1">00:00:00:00</span>'
        '<button id="track1" type="button" class="active">Track 1</button>'
        '<button id="track2" type="button">Track 2</button>'
        '<span class="badge">Space · ←/→ · 1/2 · B</span></div></div>'
        '<div class="telemetry-ribbon" aria-label="Subordinate telemetry ribbon">'
        '<div class="kc-bezel"><div class="ribbon-pod kc-film kc-film-d2"><p class="card-kicker">Gate Telemetry</p>'
        '<div class="stat-row"><span class="stat-item"><span class="stat-label">State</span><span class="stat-value" id="gateStateVal">Standby</span></span>'
        '<span class="stat-item"><span class="stat-label">TC</span><span class="stat-value" id="tcVal">00:00:00:00</span></span>'
        '<span class="stat-item"><span class="stat-label">Bus</span><span class="stat-value" id="audioBusVal">Track 1</span></span></div></div></div>'
        '<div class="kc-bezel"><div class="ribbon-pod kc-film kc-film-d2"><p class="card-kicker">Audio Stem Matrix</p><div class="stem-list">'
        '<div class="stem-row kc-film-d1"><span class="stem-name">Track 1 · Program</span><span id="stem1" class="kc-led is-live" aria-hidden="true"></span></div>'
        '<div class="stem-row kc-film-d1"><span class="stem-name">Track 2 · Alternate</span><span id="stem2" class="kc-led" aria-hidden="true"></span></div></div></div></div>'
        f'<div class="kc-bezel"><details id="timeline" class="timeline-drawer kc-film kc-film-d2"><summary>Manifest JSON</summary><pre id="out">{STANDBY_PLACEHOLDER}</pre></details></div>'
        "</div></section>"
    )
    ab = (
        '<section id="abSection" class="hidden" aria-label="Blinded A/B optical comparator">'
        '<div class="kc-bezel"><div class="ab-toolbar kc-film kc-film-d3"><div class="rail-group"><label for="pairSelect" class="card-kicker">Active Pair</label><select id="pairSelect"></select></div><span id="commitmentBadge" class="badge">Commitment: pending</span></div></div>'
        '<div class="ab-grid">'
        '<div class="kc-bezel"><div class="panel kc-film-surface kc-pending kc-corner-reticles" id="panelA"><span class="kc-film" aria-hidden="true"></span><span class="kc-sheen" aria-hidden="true"></span><span class="kc-emission" aria-hidden="true"></span><div class="panel-head"><strong id="labelA">Candidate A</strong><span class="badge">Slot A</span></div><video id="playerA" playsinline></video><div id="defectsA" class="defects-box"></div></div></div>'
        '<div class="kc-bezel"><div class="panel kc-film-surface kc-pending kc-corner-reticles" id="panelB"><span class="kc-film" aria-hidden="true"></span><span class="kc-sheen" aria-hidden="true"></span><span class="kc-emission" aria-hidden="true"></span><div class="panel-head"><strong id="labelB">Candidate B</strong><span class="badge">Slot B</span></div><video id="playerB" playsinline></video><div id="defectsB" class="defects-box"></div></div></div>'
        '</div><div class="kc-bezel" style="margin-top:0.5rem"><div class="ab-controls kc-film kc-film-d3">'
        '<button id="playPauseBtn" type="button" class="primary">Play / Pause</button><button id="stepBackBtn" type="button">-1 frame</button><button id="stepFwdBtn" type="button">+1 frame</button>'
        '<div class="scrub-wrap"><input id="scrubBar" class="kc-range" type="range" min="0" max="100" step="0.01" value="0" aria-label="A/B synchronized scrubber"/></div>'
        '<span id="timeLabel" class="tc-readout kc-film-d1">0.00s</span><button id="audioABtn" type="button" class="active">Audio A (1)</button><button id="audioBBtn" type="button">Audio B (2)</button></div></div>'
        '<div class="vote-bar"><button id="voteABtn" type="button">Prefer A</button><button id="voteTieBtn" type="button">Tie</button><button id="voteBBtn" type="button">Prefer B</button><button id="exportVotesBtn" type="button" class="primary">Export blinded_votes.json</button></div>'
        '<div class="kc-bezel" style="margin-top:0.5rem"><details class="timeline-drawer kc-film kc-film-d2"><summary>Committed Blinded Votes</summary><pre id="abVotesOut">[]</pre></details></div></section>'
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
        f"<title>Kinocut review surface</title>\n<style>\n{build_all_states_css()}\n{_SURFACE_CSS}\n</style>\n</head>\n"
        '<body class="kc-weave">\n<div class="kc-darkroom-plate" aria-hidden="true"></div><div class="kc-film-grain" aria-hidden="true"></div>\n'
        '<main class="shell">\n<div class="kc-bezel topbar-bezel">\n'
        '<header class="topbar kc-film kc-film-d3 kc-collar">'
        f'<div class="brand"><div class="crest-well kc-film-d1">{get_lab_crest_svg(sys_id, 18)}</div>'
        "<h1>KINOCUT · Review</h1>"
        f'<div class="status-pill kc-film-d1" role="status" aria-live="polite"><span id="topLed" class="kc-led" aria-hidden="true"></span><p id="status">Darkroom Gate · Standby</p></div></div>'
        f'<div class="topbar-right">{inspector}</div></header></div>\n'
        f"{_build_body_html()}\n</main>\n"
        '<footer class="bottom-rail kc-film kc-film-d3" aria-label="Transport and chemical telemetry">\n'
        f'<div class="rail-group"><span id="railLed" class="kc-led" aria-hidden="true"></span><span id="railFormula" class="rail-strong">{spec.chemistry_formula}</span><span class="rail-sep">·</span><span id="railTc">00:00:00:00 · F000000</span></div>\n'
        f'<div class="rail-group"><span>Density <strong id="railDensity" class="rail-strong">{round(pres * 100)}%</strong></span><span class="rail-sep">·</span><span id="railCommit">Single-cut mode</span></div>\n'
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
