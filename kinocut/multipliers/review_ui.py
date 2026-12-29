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
from ..ffmpeg_helpers import _atomic_artifact, _open_staged_writer, _validate_artifact_location, _validate_artifact_path
from ..film_chemistry_themes import (
    DEFAULT_FILM_CHEMISTRY_SYSTEM,
    DEFAULT_HALATION,
    DEFAULT_PRESENCE,
    FILM_CHEMISTRY_SYSTEMS,
    build_all_states_css,
    build_bath_inspector_html,
    build_bath_inspector_js,
    build_brand_fonts_css,
    get_kinocut_wordmark_svg,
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
SHARED_FONTS_CSS_NAME = "kinocut-fonts.css"
_SAFE_NAME_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9._-]*$")

_GATE_RETICLE_SVG = '<svg class="gate-reticle-svg" viewBox="0 0 740 400" fill="none" preserveAspectRatio="xMidYMid meet" aria-hidden="true"><path d="M18.5 42V10h32M689.5 10h32v32M18.5 358v32h32M689.5 390h32v-32" fill="none" stroke="currentColor" stroke-opacity=".62" stroke-width="1.5" stroke-linecap="square"/></svg>'
_STANDBY_APERTURE_HTML = """<div class="standby-aperture"><svg class="standby-gate-svg" viewBox="0 0 740 400" fill="none" aria-hidden="true"><path d="M18.5 46V10h36M685.5 10h36v36M18.5 354v36h36M685.5 390h36v-36" stroke="currentColor" stroke-opacity=".76" stroke-width="1.4" stroke-linecap="square"/><circle cx="370" cy="200" r="182" stroke="currentColor" stroke-opacity=".12" stroke-width="1"/><path d="M194.7 144A184 184 0 0 0 194.7 256M545.3 144A184 184 0 0 1 545.3 256" stroke="currentColor" stroke-opacity=".28" stroke-width="1" stroke-dasharray="3 5"/><path d="M18.5 200h24M697.5 200h24M370 10v16M370 374v16" stroke="currentColor" stroke-opacity=".36" stroke-width="1"/></svg><div class="standby-core"><span class="standby-crest" data-kc-crest="true" aria-hidden="true"></span><span class="standby-frame-tag">Open Gate · 1.85:1 · 24 fps</span><p class="standby-title"><em>Awaiting</em> rendered cut</p><p class="standby-sub">Drop or render a timeline cut into the projection gate.</p></div></div>"""
_SPROCKET_SVG = "url(\"data:image/svg+xml,%3Csvg xmlns='http:%2F%2Fwww.w3.org%2F2000%2Fsvg' width='14' height='28' fill='none'%3E%3Crect x='3' y='8.5' width='8' height='11' rx='2' fill='%23050608' fill-opacity='.76' stroke='%23ffffff' stroke-opacity='.28' stroke-width='.7'/%3E%3C/svg%3E\")"
_SPROCKET_LIGHT_SVG = "url(\"data:image/svg+xml,%3Csvg xmlns='http:%2F%2Fwww.w3.org%2F2000%2Fsvg' width='14' height='28' fill='none'%3E%3Crect x='3' y='8.5' width='8' height='11' rx='2' fill='%23eef4f7' fill-opacity='.94' stroke='%231b2d38' stroke-opacity='.42' stroke-width='.7'/%3E%3C/svg%3E\")"

_SELECT_CHEVRON_DARK = "url(\"data:image/svg+xml,%3Csvg xmlns='http:%2F%2Fwww.w3.org%2F2000%2Fsvg' width='12' height='12' viewBox='0 0 12 12' fill='none'%3E%3Cpath d='M2.5 4.5L6 8l3.5-3.5' stroke='%23cfd4df' stroke-width='1.5' stroke-linecap='round' stroke-linejoin='round'/%3E%3C/svg%3E\")"
_SELECT_CHEVRON_LIGHT = "url(\"data:image/svg+xml,%3Csvg xmlns='http:%2F%2Fwww.w3.org%2F2000%2Fsvg' width='12' height='12' viewBox='0 0 12 12' fill='none'%3E%3Cpath d='M2.5 4.5L6 8l3.5-3.5' stroke='%232f2c27' stroke-width='1.5' stroke-linecap='round' stroke-linejoin='round'/%3E%3C/svg%3E\")"

_SURFACE_CSS = f"""*{{box-sizing:border-box}}html,body{{max-width:100%;overflow-x:hidden}}
body{{margin:0;padding:.55rem 1rem 2.65rem;min-height:100vh;background-color:var(--kc-bg-void);color:var(--kc-text);font:400 .88rem/1.45 var(--kc-font-body)}}
.shell{{position:relative;z-index:2;max-width:1184px;margin:0 auto;display:flex;flex-direction:column;gap:.55rem;min-width:0}}
.topbar-bezel{{z-index:30}}.topbar{{position:relative;z-index:30;min-height:54px;padding:.3rem 0 .5rem;display:flex;align-items:center;justify-content:space-between;gap:.75rem;overflow:visible;border:0;border-bottom:1px solid var(--kc-line);border-radius:0;background:transparent;backdrop-filter:none;-webkit-backdrop-filter:none;box-shadow:none}}
.brand,.topbar-right{{display:flex;align-items:center;gap:.65rem;min-width:0}}.bath-index{{font:600 .78rem/1 var(--kc-font-mono);letter-spacing:.08em;color:var(--kc-cyan);padding:.26rem .42rem;border:1px solid var(--kc-line-hot);border-radius:var(--kc-r-xs);background:rgb(var(--kc-cyan-rgb)/.08);font-variant-numeric:tabular-nums}}
.crest-well{{width:30px;height:30px;flex:0 0 30px;display:grid;place-items:center;border-radius:var(--kc-radius-sm);color:var(--kc-text);box-shadow:inset 0 1px 0 var(--kc-meniscus-top),0 0 0 1px var(--kc-line)}}
.crest-well svg{{width:20px;height:20px;display:block}}
h1{{margin:0;display:inline-flex;align-items:center;gap:.55rem;font:700 1.05rem/1 var(--kc-font-display);letter-spacing:-.01em;color:var(--kc-text);white-space:nowrap}}.kc-wordmark{{display:block;flex:0 0 auto}}.bay-tag{{font:600 .66rem/1 var(--kc-font-mono);letter-spacing:.12em;text-transform:uppercase;color:var(--kc-muted);padding:.22rem .42rem;border:1px solid var(--kc-line);border-radius:var(--kc-r-xs)}}
.status-pill{{display:inline-flex;align-items:center;gap:.45rem;min-height:30px;padding:.24rem .62rem;border-radius:var(--kc-radius-sm);font:500 .75rem/1.2 var(--kc-font-body);color:var(--kc-muted);box-shadow:inset 0 0 0 1px var(--kc-line);max-width:340px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}}
#status{{margin:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}}
.kc-led{{width:6px;height:6px;flex:0 0 6px;border-radius:50%;background:var(--kc-dim);transition:background 200ms var(--kc-ease-out),box-shadow 200ms var(--kc-ease-out)}}
.kc-led.is-live{{background:var(--kc-mint);box-shadow:0 0 8px var(--kc-mint)}}.kc-led.is-err{{background:var(--kc-magenta);box-shadow:0 0 8px var(--kc-magenta)}}
.kc-inspector-trigger{{background:rgb(var(--kc-depth-tint-rgb-2)/.28);border:1px solid var(--kc-line)}}.topbar .kc-inspector-popover{{right:48px;padding:0}}
.workbench{{display:flex;flex-direction:column;gap:.55rem;min-width:0}}
.hero-stage-wrap{{position:relative;width:100%;min-width:0;display:flex;justify-content:center}}
.hero-stage-wrap::before{{content:"";position:absolute;inset:-14px 2% -10px;z-index:0;pointer-events:none;border-radius:24px;background:radial-gradient(ellipse 68% 58% at 50% 48%,rgb(var(--kc-accent-rgb)/.18),transparent 72%);filter:blur(26px);opacity:calc(.32 + .48 * var(--kc-halation))}}
.hero-stage-bezel{{position:relative;z-index:1;width:100%;padding:0;display:flex;justify-content:center;border-radius:calc(var(--kc-radius) + 3px)}}
.gate-frame{{position:relative;aspect-ratio:16/9;width:100%;max-width:100%;max-height:min(74vh,666px);margin:0 auto;border-radius:var(--kc-radius);overflow:hidden;background:rgb(var(--kc-depth-tint-rgb-2)/.26);box-shadow:inset 0 1px 0 var(--kc-meniscus-top),0 0 0 1px var(--kc-line),0 18px 46px rgb(0 0 0/.28)}}
.gate-frame.has-media{{width:100%;max-height:min(74vh,666px);background:transparent}}
.gate-frame video{{position:relative;z-index:1;display:block;width:100%;height:100%;object-fit:cover;background:transparent}}.gate-frame:not(.has-media) video{{opacity:0;pointer-events:none}}
.film-rail{{position:absolute;top:0;bottom:0;width:32px;z-index:6;pointer-events:none;display:flex;align-items:center;justify-content:center;background:linear-gradient(90deg,rgb(3 5 8/.97),rgb(7 11 16/.95));border-color:rgb(200 220 230/.14);border-style:solid;border-width:0}}.film-rail::before{{content:"";position:absolute;top:6px;bottom:6px;width:14px;background-image:{_SPROCKET_SVG};background-repeat:no-repeat space;background-position:center top;opacity:.88}}.film-rail.rail-l{{left:0;border-right-width:1px}}.film-rail.rail-l::before{{left:2px}}.film-rail.rail-r{{right:0;border-left-width:1px;background:linear-gradient(270deg,rgb(3 5 8/.97),rgb(7 11 16/.95))}}.film-rail.rail-r::before{{right:2px}}.rail-edge{{position:relative;z-index:2;writing-mode:vertical-rl;transform:rotate(180deg);font:400 .52rem/1 var(--kc-font-mono);letter-spacing:.14em;color:rgb(var(--kc-accent-rgb)/.88);background:transparent;padding:0;white-space:nowrap}}.rail-l .rail-edge{{margin-left:14px}}.rail-r .rail-edge{{margin-right:14px}}[data-kc-mode="light"] .film-rail{{background:linear-gradient(90deg,rgb(228 237 242/.97),rgb(238 244 248/.95));border-color:rgb(27 45 56/.24)}}[data-kc-mode="light"] .film-rail.rail-r{{background:linear-gradient(270deg,rgb(228 237 242/.97),rgb(238 244 248/.95))}}[data-kc-mode="light"] .film-rail::before{{background-image:{_SPROCKET_LIGHT_SVG};opacity:.95}}[data-kc-mode="light"] .rail-edge{{color:var(--kc-accent);background:transparent}}
.gate-optics{{position:absolute;inset:10px 44px 58px 44px;z-index:5;pointer-events:none;color:var(--kc-accent);display:flex;align-items:center;justify-content:center;opacity:0;transition:opacity 200ms var(--kc-ease-out)}}.gate-frame.has-media .gate-optics,.ab-stage:not(.is-side) .gate-optics{{opacity:1}}.gate-reticle-svg{{width:100%;height:100%;display:block;transition:opacity 180ms var(--kc-ease-out)}}.shell:has(#kcInspectorPopover:not([hidden])) .gate-reticle-svg{{opacity:0}}
.gate-hud{{position:absolute;top:8px;left:50%;transform:translateX(-50%);font:400 .66rem/1 var(--kc-font-mono);letter-spacing:.1em;color:var(--kc-text);background:rgb(var(--kc-depth-tint-rgb)/.58);backdrop-filter:blur(8px) saturate(160%);-webkit-backdrop-filter:blur(8px) saturate(160%);padding:4px 9px;border-radius:6px;box-shadow:inset 0 0 0 1px var(--kc-line);white-space:nowrap;pointer-events:none}}.gate-hud.ab-hud{{top:11px;z-index:9}}.ab-stage.is-side .gate-optics,.ab-stage.is-side .ab-hud{{display:none}}[data-kc-mode="light"] .gate-hud{{background:rgb(255 253 249/.84)}}
.gate-standby{{position:absolute;inset:0;z-index:2;display:flex;align-items:center;justify-content:center;padding:1.5rem 2.6rem;background:radial-gradient(ellipse 62% 56% at 50% 48%,rgb(var(--kc-accent-rgb)/.22),rgb(var(--kc-accent-rgb)/.07) 52%,transparent 78%),linear-gradient(155deg,rgb(var(--kc-depth-tint-rgb)/.30),rgb(var(--kc-depth-tint-rgb-2)/.20));backdrop-filter:blur(10px) saturate(150%);-webkit-backdrop-filter:blur(10px) saturate(150%);pointer-events:none;transition:opacity 220ms var(--kc-ease-out)}}
.gate-frame.has-media .gate-standby{{opacity:0;visibility:hidden}}
.standby-aperture{{position:relative;display:grid;place-items:center;width:80%;max-width:925px;aspect-ratio:1.85/1;max-height:84%;text-align:center;color:var(--kc-accent)}}.standby-gate-svg{{position:absolute;inset:0;width:100%;height:100%;display:block;filter:drop-shadow(0 0 18px rgb(var(--kc-accent-rgb)/.18))}}.standby-core{{position:relative;z-index:2;display:flex;flex-direction:column;align-items:center;gap:.45rem;padding:1rem}}
.standby-crest{{width:44px;height:44px;display:grid;place-items:center;border-radius:50%;background:rgb(var(--kc-depth-tint-rgb)/.62);box-shadow:inset 0 1px 0 var(--kc-meniscus-top),0 0 0 1px var(--kc-line-strong),0 0 22px rgb(var(--kc-accent-rgb)/.22);margin-bottom:.25rem}}.standby-crest svg{{width:24px;height:24px;display:block}}
.standby-frame-tag{{font:400 .7rem/1 var(--kc-font-mono);color:var(--kc-accent);letter-spacing:.12em;text-transform:uppercase}}
.standby-title{{margin:.1rem 0 0;font:700 2.05rem/1.08 var(--kc-font-display);letter-spacing:-.025em;color:var(--kc-text)}}.standby-title em{{font-style:normal;color:var(--kc-cyan)}}.standby-sub{{margin:0;max-width:44ch;font:400 .86rem/1.45 var(--kc-font-body);color:var(--kc-muted)}}
.transport-dock,.ab-controls{{position:absolute;left:32px;right:32px;bottom:0;z-index:9;padding:.48rem .85rem;border-radius:0;border-top:1px solid var(--kc-line-strong);display:flex;align-items:center;gap:.45rem;min-width:0;background:linear-gradient(180deg,rgb(var(--kc-depth-tint-rgb)/.36),rgb(var(--kc-depth-tint-rgb-2)/.44));backdrop-filter:blur(8px) saturate(180%);-webkit-backdrop-filter:blur(8px) saturate(180%);box-shadow:inset 0 1px 0 var(--kc-meniscus-top);transition:opacity 220ms var(--kc-ease-out),transform 220ms var(--kc-ease-out)}}
.transport-dock button,.ab-controls button{{background:rgb(var(--kc-depth-tint-rgb)/.68);border-color:var(--kc-line-strong)}}
.transport-dock button:hover,.ab-controls button:hover{{border-color:var(--kc-accent);background:linear-gradient(180deg,rgb(var(--kc-accent-rgb)/.18),rgb(var(--kc-accent-rgb)/.10)),rgb(var(--kc-depth-tint-rgb)/.74)}}
.transport-dock button.primary,.ab-controls button.primary,.ab-controls button.active{{background:linear-gradient(180deg,rgb(var(--kc-accent-rgb)/.18),rgb(var(--kc-accent-rgb)/.08)),rgb(var(--kc-depth-tint-rgb)/.74);border-color:var(--kc-accent)}}
.transport-dock button.primary:hover,.ab-controls button.primary:hover,.ab-controls button.active:hover{{background:linear-gradient(180deg,rgb(var(--kc-accent-rgb)/.24),rgb(var(--kc-accent-rgb)/.12)),rgb(var(--kc-depth-tint-rgb)/.76)}}
.gate-frame:not(.has-media) .transport-dock{{display:none}}
.gate-frame.is-playing.is-idle .transport-dock{{opacity:0;transform:translateY(6px);pointer-events:none}}
.gate-frame:hover .transport-dock,.gate-frame:focus-within .transport-dock,.gate-frame:not(.is-playing) .transport-dock{{opacity:1;transform:translateY(0);pointer-events:auto}}
.gate-frame:not(.has-media):hover .transport-dock{{display:none}}
button,select{{min-height:40px;padding:.38rem .75rem;border-radius:var(--kc-radius-sm);border:1px solid var(--kc-line);background:rgb(var(--kc-depth-tint-rgb)/.32);color:var(--kc-text);font:500 .8rem/1.15 var(--kc-font-body);cursor:pointer;backdrop-filter:blur(12px) saturate(155%);-webkit-backdrop-filter:blur(12px) saturate(155%);box-shadow:inset 0 1px 0 var(--kc-meniscus-top);transition:border-color 150ms var(--kc-ease-out),background 150ms var(--kc-ease-out),transform 120ms var(--kc-ease-out)}}
select{{appearance:none;-webkit-appearance:none;padding-right:1.95rem;background-image:{_SELECT_CHEVRON_DARK};background-repeat:no-repeat;background-position:right .65rem center;background-size:12px 12px}}
[data-kc-mode="light"] select{{background-image:{_SELECT_CHEVRON_LIGHT}}}
[data-kc-mode="light"] .transport-dock,[data-kc-mode="light"] .ab-controls{{background:linear-gradient(180deg,rgb(12 24 34/.18),rgb(8 18 26/.28));backdrop-filter:blur(10px) saturate(145%);-webkit-backdrop-filter:blur(10px) saturate(145%);box-shadow:inset 0 1px 0 rgb(248 251 253/.42)}}
[data-kc-mode="light"] .transport-dock .kc-range,[data-kc-mode="light"] .ab-controls .kc-range{{background:rgb(12 24 34/.84);box-shadow:0 0 0 1px rgb(248 251 253/.84)}}
[data-kc-mode="light"] .transport-dock button,[data-kc-mode="light"] .ab-controls button{{background:rgb(248 251 253/.92);border-color:var(--kc-line-strong);color:var(--kc-text)}}
[data-kc-mode="light"] .transport-dock button:hover,[data-kc-mode="light"] .ab-controls button:hover{{background:rgb(248 251 253/.97);border-color:var(--kc-accent)}}
[data-kc-mode="light"] .transport-dock button.primary,[data-kc-mode="light"] .ab-controls button.primary,[data-kc-mode="light"] .ab-controls button.active{{background:var(--kc-action);border-color:var(--kc-action);color:var(--kc-action-ink);font-weight:600}}
[data-kc-mode="light"] .transport-dock button.primary:hover,[data-kc-mode="light"] .ab-controls button.primary:hover,[data-kc-mode="light"] .ab-controls button.active:hover{{background:var(--kc-action-hi);border-color:var(--kc-action-hi)}}
[data-kc-mode="light"] .tc-readout{{background:rgb(248 251 253/.88);box-shadow:inset 0 0 0 1px var(--kc-line-strong)}}
.icon-btn{{min-width:44px;min-height:40px;padding:0 .65rem;display:inline-flex;align-items:center;justify-content:center;font-weight:600}}
button:hover{{border-color:var(--kc-accent);background:rgb(var(--kc-accent-rgb)/.16)}}button:active{{transform:translateY(1px)}}
button:disabled{{opacity:.5;cursor:not-allowed}}
button.primary,button.active{{border-color:var(--kc-accent);background:linear-gradient(180deg,rgb(var(--kc-accent-rgb)/.28),rgb(var(--kc-accent-rgb)/.14));color:var(--kc-text);font-weight:600;box-shadow:inset 0 1px 0 var(--kc-meniscus-top)}}
button.primary:hover,button.active:hover{{background:linear-gradient(180deg,rgb(var(--kc-accent-rgb)/.36),rgb(var(--kc-accent-rgb)/.20))}}
button.quiet{{background:transparent;border-color:var(--kc-line);color:var(--kc-muted)}}
button:focus-visible,select:focus-visible,input:focus-visible,summary:focus-visible,.wipe-divider:focus-visible{{outline:2px solid var(--kc-accent);outline-offset:2px}}
.tc-readout{{font:400 .78rem/1 var(--kc-font-mono);font-variant-numeric:tabular-nums;-webkit-font-smoothing:antialiased;color:var(--kc-text);background:rgb(var(--kc-depth-tint-rgb)/.64);padding:.38rem .58rem;border-radius:var(--kc-radius-sm);box-shadow:inset 0 0 0 1px var(--kc-line);min-width:6.8rem;text-align:center;white-space:nowrap}}
.scrub-wrap{{flex:1 1 160px;min-width:100px;display:flex;align-items:center}}
.badge{{font:600 .72rem/1.15 var(--kc-font-mono);padding:.26rem .55rem;border-radius:var(--kc-radius-sm);color:var(--kc-amber);box-shadow:inset 0 0 0 1px rgb(var(--kc-amber-rgb)/.42);white-space:nowrap}}
.cinema-deck{{position:relative;z-index:2;overflow:hidden;border-radius:var(--kc-radius);display:grid;grid-template-columns:minmax(0,1.45fr) minmax(0,1.05fr) auto;align-items:center;column-gap:.85rem;row-gap:0;padding:.62rem .95rem;min-width:0;box-shadow:inset 0 1px 0 var(--kc-meniscus-top),0 0 0 1px var(--kc-line-hot),0 16px 38px rgb(0 0 0/.24)}}.cinema-deck>*:not(.kc-gate-spill),.cinema-deck summary,.cinema-deck pre{{position:relative;z-index:2}}.cinema-deck:has(.timeline-drawer[open]){{row-gap:.6rem}}
.deck-stats{{display:flex;flex-wrap:wrap;align-items:baseline;gap:.35rem 0;min-width:0}}.stat-item{{display:inline-flex;flex-direction:column;gap:2px;padding:0 .85rem;border-left:1px solid var(--kc-line)}}.stat-item:first-child{{padding-left:0;border-left:0}}
.stat-label{{font:500 .66rem/1 var(--kc-font-body);color:var(--kc-dim);text-transform:uppercase;letter-spacing:.06em}}.stat-value{{font:500 .86rem/1.15 var(--kc-font-body);color:var(--kc-text);white-space:nowrap}}#gateStateVal{{color:var(--kc-cyan)}}.stat-mono{{font:500 .86rem/1.15 var(--kc-font-mono);font-variant-numeric:tabular-nums}}
.stem-list{{display:flex;flex-wrap:nowrap;gap:.5rem;min-width:0}}.stem-btn{{flex:1 1 0;min-height:40px;display:flex;align-items:center;justify-content:space-between;gap:.45rem;padding:.36rem .68rem;border-radius:var(--kc-radius-sm);border:1px solid var(--kc-line);background:rgb(var(--kc-depth-tint-rgb-2)/.24);color:var(--kc-muted);font:500 .78rem/1.1 var(--kc-font-body);white-space:nowrap}}.stem-btn.active{{border-color:var(--kc-cyan);color:var(--kc-text);background:rgb(var(--kc-cyan-rgb)/.14)}}
.timeline-drawer{{display:contents}}.timeline-drawer:not([open])>pre{{display:none}}.timeline-drawer>summary{{grid-column:3;min-height:40px;padding:.36rem .75rem;display:inline-flex;align-items:center;gap:.45rem;cursor:pointer;border-radius:var(--kc-radius-sm);border:1px solid rgb(var(--kc-amber-rgb)/.42);background:rgb(var(--kc-depth-tint-rgb-2)/.20);font:600 .74rem/1 var(--kc-font-mono);color:var(--kc-amber);list-style:none;white-space:nowrap}}.timeline-drawer>summary:hover{{border-color:var(--kc-amber);color:var(--kc-text)}}
.timeline-drawer>summary::-webkit-details-marker{{display:none}}.timeline-drawer>summary::after{{content:"+";color:var(--kc-accent);font:400 1rem/1 var(--kc-font-mono)}}.timeline-drawer[open]>summary::after{{content:"\\2212"}}
.drawer-meta{{font:500 .72rem/1 var(--kc-font-body);font-variant-numeric:tabular-nums;color:var(--kc-dim)}}
pre{{grid-column:1/-1;margin:.3rem 0 0;padding:.7rem .85rem;max-height:220px;overflow:auto;border-radius:var(--kc-radius-sm);background:rgb(var(--kc-depth-tint-rgb-2)/.46);color:var(--kc-text);border:1px solid var(--kc-line);font:.74rem/1.48 var(--kc-font-mono);overflow-wrap:anywhere;white-space:pre-wrap}}.hidden{{display:none!important}}
.ab-toolbar{{padding:.44rem .8rem;border-radius:var(--kc-radius);display:flex;flex-wrap:wrap;align-items:center;justify-content:space-between;gap:.6rem;box-shadow:inset 0 1px 0 var(--kc-meniscus-top),0 0 0 1px var(--kc-line)}}
.ab-layout-toggle{{display:inline-flex;gap:3px;padding:3px;border-radius:var(--kc-radius-sm);box-shadow:inset 0 0 0 1px var(--kc-line)}}
.ab-layout-toggle button{{min-height:34px;padding:.24rem .78rem;border:1px solid transparent;background:transparent;box-shadow:none;backdrop-filter:none;-webkit-backdrop-filter:none;font-size:.78rem;color:var(--kc-muted)}}
.ab-layout-toggle button.active{{background:rgb(var(--kc-accent-rgb)/.26);border-color:var(--kc-accent);color:var(--kc-text);font-weight:600;box-shadow:inset 0 1px 0 var(--kc-meniscus-top)}}
.ab-stage-wrap{{position:relative;margin-top:.55rem;display:flex;flex-direction:column;align-items:center}}.ab-stage-wrap>.kc-bezel{{width:100%;padding:0}}
.ab-stage{{position:relative;width:100%;max-height:min(54vh,486px);aspect-ratio:16/9;margin:0 auto;border-radius:var(--kc-radius);overflow:hidden;background:rgb(var(--kc-depth-tint-rgb-2)/.24);box-shadow:inset 0 1px 0 var(--kc-meniscus-top),0 0 0 1px var(--kc-line),0 18px 46px rgb(0 0 0/.28);user-select:none;--wipe-pct:50%}}
.ab-stage .panel{{position:absolute;inset:0;padding:0;margin:0;border-radius:0;background:transparent;min-width:0}}
.ab-stage .panel video{{display:block;width:100%;height:100%;object-fit:cover;background:transparent;border-radius:0}}
.ab-stage #panelB{{clip-path:inset(0 0 0 var(--wipe-pct,50%))}}
.wipe-divider{{position:absolute;top:0;bottom:0;left:var(--wipe-pct,50%);z-index:8;width:28px;margin-left:-14px;display:flex;align-items:center;justify-content:center;cursor:ew-resize;touch-action:none}}
.wipe-divider::before{{content:"";position:absolute;top:0;bottom:0;left:50%;width:1.5px;margin-left:-.75px;background:var(--kc-accent);box-shadow:0 0 10px rgb(var(--kc-accent-rgb)/.45)}}
.wipe-knob{{position:relative;width:30px;height:44px;border-radius:var(--kc-radius-sm);display:flex;align-items:center;justify-content:center;font:500 .78rem/1 var(--kc-font-body);color:var(--kc-text);background:rgb(var(--kc-depth-tint-rgb)/.74);backdrop-filter:blur(16px) saturate(175%);-webkit-backdrop-filter:blur(16px) saturate(175%);box-shadow:inset 0 1px 0 var(--kc-meniscus-top),0 0 0 1px var(--kc-accent),0 6px 20px rgb(0 0 0/.35)}}
.ab-corner-tag{{position:absolute;top:.7rem;z-index:5;padding:.24rem .58rem;border-radius:var(--kc-radius-sm);font:500 .74rem/1.1 var(--kc-font-body);color:var(--kc-text);background:rgb(var(--kc-depth-tint-rgb)/.70);backdrop-filter:blur(14px) saturate(160%);-webkit-backdrop-filter:blur(14px) saturate(160%);box-shadow:inset 0 1px 0 var(--kc-meniscus-top),0 0 0 1px var(--kc-line);pointer-events:none}}
.ab-corner-tag.tag-a{{left:calc(32px + .7rem)}}.ab-corner-tag.tag-b{{right:calc(32px + .7rem)}}
.ab-stage.is-side{{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:.65rem;width:100%;aspect-ratio:auto;max-height:none;background:transparent;box-shadow:none;overflow:visible}}
.ab-stage.is-side .panel{{position:relative;inset:auto;padding:.55rem;border-radius:var(--kc-radius);box-shadow:inset 0 1px 0 var(--kc-meniscus-top),0 0 0 1px var(--kc-line);background:rgb(var(--kc-depth-tint-rgb)/.20)}}
.ab-stage.is-side #panelB{{clip-path:none}}.ab-stage.is-side .panel video{{aspect-ratio:16/9;max-height:min(54vh,480px);border-radius:var(--kc-radius-sm)}}
.ab-stage.is-side .wipe-divider{{display:none}}.ab-stage.is-side .ab-corner-tag{{position:static;display:inline-flex;margin-bottom:.4rem}}
.ab-stage.is-side .ab-controls{{position:static;margin-top:.55rem;grid-column:1/-1;border-radius:var(--kc-radius);border:1px solid var(--kc-line-strong)}}
.ab-bottom-grid{{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:.55rem;margin-top:.55rem}}
.defects-panel{{padding:.52rem .75rem;border-radius:var(--kc-radius);box-shadow:inset 0 1px 0 var(--kc-meniscus-top),0 0 0 1px var(--kc-line);display:flex;flex-direction:column;gap:.38rem}}.defects-panel .section-label{{margin:0;font:500 .92rem/1.15 var(--kc-font-display);letter-spacing:-.01em;color:var(--kc-text)}}
.defects-box{{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:.34rem;font:400 .74rem var(--kc-font-body);color:var(--kc-muted)}}
.defects-box label{{display:flex;align-items:center;gap:.32rem;min-height:30px;padding:.18rem .54rem;font-size:.685rem;border-radius:var(--kc-radius-sm);box-shadow:inset 0 0 0 1px var(--kc-line);cursor:pointer;background:rgb(var(--kc-depth-tint-rgb-2)/.22);white-space:nowrap;overflow:hidden;text-overflow:ellipsis}}
.defects-box label:has(input:checked){{box-shadow:inset 0 0 0 1px var(--kc-magenta);color:var(--kc-text);background:rgb(var(--kc-magenta-rgb)/.16)}}
.vote-bar{{position:relative;z-index:2;overflow:hidden;display:flex;flex-wrap:wrap;gap:.55rem;align-items:center;margin-top:.55rem;padding:.5rem .85rem;border-radius:var(--kc-radius);box-shadow:inset 0 1px 0 var(--kc-meniscus-top),0 0 0 1px var(--kc-line)}}.vote-bar>*:not(.kc-gate-spill){{position:relative;z-index:2}}.verdict-lead{{font:400 .84rem/1.1 var(--kc-font-body);color:var(--kc-muted);margin-right:auto}}.verdict-lead em{{font:700 .84rem/1 var(--kc-font-display);font-style:normal;letter-spacing:.02em;color:var(--kc-amber)}}.vote-bar .vote-choice{{display:inline-flex;align-items:center;justify-content:center;min-width:7.4rem;min-height:42px;padding:.4rem 1.05rem;font-weight:600;border:1px solid var(--kc-line-strong);background:rgb(var(--kc-depth-tint-rgb)/.56);color:var(--kc-text)}}[data-kc-mode="light"] .vote-bar .vote-choice{{background:rgb(248 251 253/.82)}}.vote-bar .vote-choice.prefer{{border-color:rgb(var(--kc-cyan-rgb)/.54);background:rgb(var(--kc-depth-tint-rgb)/.62);color:var(--kc-text)}}.vote-bar .vote-choice.prefer:hover,.vote-bar .vote-choice.active{{border-color:var(--kc-cyan);background:linear-gradient(180deg,rgb(var(--kc-cyan-rgb)/.26),rgb(var(--kc-cyan-rgb)/.12))}}.vote-sep{{width:1px;height:26px;background:var(--kc-line);margin:0 .2rem}}
.ab-votes-drawer{{display:block;margin-top:.55rem;border-radius:var(--kc-radius);overflow:hidden;box-shadow:inset 0 1px 0 var(--kc-meniscus-top),0 0 0 1px var(--kc-line)}}.ab-votes-drawer>summary{{min-height:38px;padding:.4rem .85rem;display:flex;align-items:center;justify-content:space-between;cursor:pointer;font:500 .76rem/1 var(--kc-font-body);color:var(--kc-muted);list-style:none}}.ab-votes-drawer pre{{margin:0;border:0;border-top:1px solid var(--kc-line);border-radius:0}}
.bottom-rail{{position:fixed;left:0;right:0;bottom:0;z-index:25;height:30px;padding:0 1rem;border-top:1px solid var(--kc-line);display:flex;align-items:center;justify-content:space-between;gap:.65rem;font:400 .72rem/1 var(--kc-font-body);color:var(--kc-muted)}}
.rail-group{{display:inline-flex;align-items:center;gap:.5rem;min-width:0;white-space:nowrap}}.rail-sep{{color:var(--kc-dim)}}.rail-strong{{color:var(--kc-text);font-weight:500}}.rail-mono{{font-family:var(--kc-font-mono);font-variant-numeric:tabular-nums}}
[data-kc-solid="true"] .film-rail,[data-kc-solid="true"] .gate-optics{{display:none!important}}[data-kc-solid="true"] .transport-dock,[data-kc-solid="true"] .ab-controls{{left:0!important;right:0!important}}[data-kc-solid="true"] .gate-standby,[data-kc-solid="true"] button,[data-kc-solid="true"] select,[data-kc-solid="true"] .wipe-knob,[data-kc-solid="true"] .ab-corner-tag,[data-kc-solid="true"] .transport-dock,[data-kc-solid="true"] .ab-controls,[data-kc-solid="true"] .tc-readout,[data-kc-solid="true"] .gate-hud,[data-kc-solid="true"] .cinema-deck,[data-kc-solid="true"] .vote-bar{{background:var(--kc-surface-1)!important;backdrop-filter:none!important;-webkit-backdrop-filter:none!important}}
@media (max-width:900px){{.cinema-deck,.ab-bottom-grid,.ab-stage.is-side{{grid-template-columns:minmax(0,1fr)}}.timeline-drawer>summary{{grid-column:1}}.film-rail,.gate-optics,.ab-hud{{display:none}}.gate-frame.has-media{{height:auto;width:100%}}.transport-dock,.ab-controls{{flex-wrap:wrap;position:static;left:0;right:0;margin-top:.5rem;border-radius:var(--kc-radius);border:1px solid var(--kc-line-strong)}}.ab-corner-tag.tag-a{{left:.7rem}}.ab-corner-tag.tag-b{{right:.7rem}}.gate-frame.is-playing.is-idle .transport-dock{{opacity:1;pointer-events:auto;transform:none}}}}
@media (max-width:600px){{body{{padding:.45rem .45rem 3.4rem}}.topbar{{flex-wrap:wrap}}.bottom-rail{{height:auto;padding:.4rem .6rem;flex-wrap:wrap;font-size:.68rem}}}}
@media (prefers-reduced-transparency:reduce){{.film-rail,.gate-optics{{display:none!important}}.transport-dock,.ab-controls{{left:0!important;right:0!important}}.gate-standby,button,select,.wipe-knob,.ab-corner-tag,.transport-dock,.ab-controls,.tc-readout,.gate-hud,.cinema-deck,.vote-bar{{background:Canvas!important;color:CanvasText!important;backdrop-filter:none!important;-webkit-backdrop-filter:none!important;box-shadow:0 0 0 1px CanvasText!important}}}}
@media (forced-colors:active){{.kc-led.is-live,.kc-led.is-err{{box-shadow:none;border:1px solid CanvasText}}.film-rail,.gate-optics{{display:none!important}}.transport-dock,.ab-controls{{left:0!important;right:0!important}}.gate-standby,.wipe-knob,.ab-corner-tag,.transport-dock,.ab-controls,.status-pill,.badge,.stem-btn,.tc-readout,.gate-hud,.cinema-deck,.vote-bar{{background:Canvas!important;color:CanvasText!important;border:1px solid CanvasText!important;backdrop-filter:none!important;-webkit-backdrop-filter:none!important;box-shadow:none!important}}button,select{{background:ButtonFace!important;color:ButtonText!important;border:1px solid ButtonText!important;backdrop-filter:none!important;-webkit-backdrop-filter:none!important;box-shadow:none!important}}}}"""

_REVIEW_JS = """const params = new URLSearchParams(location.search); __FILM_THEME_INIT_JS__
const FORMULAS = {'silver-halide':'Ag · CaCO₃ · Optical Calcite','ecn2-bath':'Basalt · Cyan / Amber / Magenta','safelight-fixer':'650nm · Basalt / Gate Magenta'};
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
  const sys = (root && root.dataset && root.dataset.kcTheme) || 'ecn2-bath';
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
function fitAspect(container, video) { if (container && video && container.style && video.videoWidth > 0 && video.videoHeight > 0) { container.style.aspectRatio = video.videoWidth + ' / ' + video.videoHeight; if (container.style.setProperty) container.style.setProperty('--kc-media-aspect', (video.videoWidth / video.videoHeight).toFixed(4)); } }
const timelineUrl = safeFilename(params.get('timeline')) || __DEFAULT_TIMELINE__;
const mediaUrl = safeFilename(params.get('media'));
const sessionUrl = safeFilename(params.get('session')) || __DEFAULT_SESSION__;
const status = byId('status'), out = byId('out'), player = byId('player'), gateFrame = byId('gateFrame');
let pollTimer = null, idleTimer = null, abActive = false, loadedOnce = false, lastTimelineRaw = '', singleFps = 24;
let abKeyHandler = null;
const markHasMedia = () => {
  setCls(gateFrame, 'has-media', true);
  ['playPause', 'backFrame', 'forwardFrame', 'muteBtn', 'fsBtn', 'singleScrub'].forEach((id) => { const el = byId(id); if (el) el.disabled = false; });
};
if (!mediaUrl) ['playPause', 'backFrame', 'forwardFrame', 'muteBtn', 'fsBtn', 'singleScrub'].forEach((id) => { const el = byId(id); if (el) el.disabled = true; });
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
  const t = player.currentTime || 0, stc = byId('singleTimecode'), scrub = byId('singleScrub'), gh = byId('gateHud');
  if (stc) stc.textContent = fmtTc(t, singleFps); if (scrub) scrub.value = String(t);
  if (gh) gh.textContent = 'GATE 1.85:1 · 180° · FRM ' + String(Math.floor(t * singleFps)).padStart(4, '0') + ' / ' + String(Math.max(1, Math.floor((Number.isFinite(player.duration) ? player.duration : 0) * singleFps))).padStart(4, '0');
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
  player.addEventListener('loadedmetadata', () => { fitAspect(gateFrame, player); const sc = byId('singleScrub'); if (sc && Number.isFinite(player.duration)) sc.max = String(player.duration); const dv = byId('durVal'); if (dv && Number.isFinite(player.duration)) dv.textContent = fmtTc(player.duration, singleFps); const rv = byId('resVal'); if (rv && player.videoWidth > 0) rv.textContent = player.videoWidth + '\u00d7' + player.videoHeight; updateSingleTc(); });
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
      if (commitmentBadge) { commitmentBadge.textContent = 'Blinded · locked'; if (commitmentBadge.setAttribute) commitmentBadge.setAttribute('title', 'Commitment ' + pair.commitment_sha256); }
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
      const vals = Object.values(votesByPair); if (abVotesOut) abVotesOut.textContent = JSON.stringify(vals, null, 2); setCls(byId('abVotesDrawer'), 'hidden', false);
      setCls(byId('voteABtn'), 'active', choice === 'A'); setCls(byId('voteBBtn'), 'active', choice === 'B'); setCls(byId('voteTieBtn'), 'active', choice === 'tie');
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
    rails = '<div class="film-rail rail-l" aria-hidden="true"><span class="rail-edge" data-kc-edge-code="true">BAY 02 · KYANITE BASALT ◆ 24FPS</span></div><div class="film-rail rail-r" aria-hidden="true"><span class="rail-edge">24 FPS · 35MM ◆ 24A</span></div>'
    return (
        f'<section id="singleSection" class="workbench" aria-label="Single-cut review workbench">'
        f'<div class="hero-stage-wrap"><div class="kc-bezel hero-stage-bezel"><div id="gateFrame" class="gate-frame"><video id="player" playsinline></video>{rails}<div class="gate-optics" aria-hidden="true">{_GATE_RETICLE_SVG}<span class="gate-hud" id="gateHud">GATE 1.85:1 · 180° · FRM 0000 / 0000</span></div>'
        f'<div class="gate-standby" aria-hidden="true">{_STANDBY_APERTURE_HTML}</div><div class="transport-dock kc-film kc-film-d3" aria-label="Transport deck">'
        '<button id="playPause" type="button" class="primary icon-btn" title="Play or pause (Space)">Play</button><button id="backFrame" type="button" class="icon-btn" aria-label="Step back one frame" title="Previous frame (Left Arrow)">\u22121f</button><button id="forwardFrame" type="button" class="icon-btn" aria-label="Step forward one frame" title="Next frame (Right Arrow)">+1f</button>'
        '<div class="scrub-wrap"><input id="singleScrub" class="kc-range" type="range" min="0" max="100" step="0.0417" value="0" aria-label="Timeline scrubber"/></div><span id="singleTimecode" class="tc-readout kc-film-d1">00:00:00:00</span><button id="muteBtn" type="button" class="icon-btn" aria-pressed="false" title="Mute or unmute (M)">Mute</button><button id="fsBtn" type="button" class="icon-btn" aria-label="Toggle fullscreen" title="Fullscreen (F)">Full</button></div></div></div></div>'
        '<div class="cinema-deck kc-film kc-film-d3" aria-label="Gate telemetry, audio stems, and manifest"><div class="deck-stats"><span class="stat-item"><span class="stat-label">State</span><span class="stat-value" id="gateStateVal">Standby</span></span><span class="stat-item"><span class="stat-label">Format</span><span class="stat-value stat-mono" id="resVal">—</span></span><span class="stat-item"><span class="stat-label">FPS</span><span class="stat-value stat-mono" id="fpsVal">24</span></span><span class="stat-item"><span class="stat-label">Duration</span><span class="stat-value stat-mono" id="durVal">—</span></span><span class="stat-item"><span class="stat-label">Audio</span><span class="stat-value" id="audioBusVal">Track 1</span></span></div>'
        '<div class="stem-list"><button id="track1" type="button" class="stem-btn active" aria-pressed="true" title="Switch to Track 1 (1)"><span>Track 1 · Program</span><span id="stem1" class="kc-led is-live" aria-hidden="true"></span></button><button id="track2" type="button" class="stem-btn" aria-pressed="false" title="Switch to Track 2 (2)"><span>Track 2 · Alternate</span><span id="stem2" class="kc-led" aria-hidden="true"></span></button></div>'
        f'<details id="timeline" class="timeline-drawer"><summary>Manifest · <span id="manifestMeta" class="drawer-meta">Empty</span></summary><pre id="out">{STANDBY_PLACEHOLDER}</pre></details></div></section>\n'
        '<section id="abSection" class="hidden" aria-label="Blinded A/B comparator"><div class="ab-toolbar kc-film kc-film-d3"><div class="rail-group"><label for="pairSelect" class="section-label">Pair</label><select id="pairSelect"></select></div><div class="ab-layout-toggle" role="group" aria-label="Comparator layout"><button id="abLayoutSplit" type="button" class="active">Split</button><button id="abLayoutSide" type="button">Side-by-side</button></div><span id="commitmentBadge" class="badge">Commitment pending</span></div>'
        f'<div class="ab-stage-wrap"><div class="kc-bezel"><div id="abStage" class="ab-stage">{rails}<div class="gate-optics" aria-hidden="true">{_GATE_RETICLE_SVG}</div><span class="gate-hud ab-hud" id="abHud">GATE 1.85:1 · SPLIT · SYNC LOCKED</span><div class="panel" id="panelA"><span class="ab-corner-tag tag-a" id="labelA">Cut A</span><video id="playerA" playsinline></video></div><div class="panel" id="panelB"><span class="ab-corner-tag tag-b" id="labelB">Cut B</span><video id="playerB" playsinline></video></div><div id="wipeDivider" class="wipe-divider" role="slider" tabindex="0" aria-label="A/B split-wipe divider" aria-valuemin="0" aria-valuemax="100" aria-valuenow="50"><span class="wipe-knob" aria-hidden="true">↔</span></div>'
        '<div class="ab-controls" aria-label="A/B transport"><button id="playPauseBtn" type="button" class="primary icon-btn" title="Play or pause (Space)">Play</button><button id="stepBackBtn" type="button" class="icon-btn" title="Previous frame (Left Arrow)">\u22121f</button><button id="stepFwdBtn" type="button" class="icon-btn" title="Next frame (Right Arrow)">+1f</button><div class="scrub-wrap"><input id="scrubBar" class="kc-range" type="range" min="0" max="100" step="0.01" value="0" aria-label="A/B synchronized scrubber"/></div><span id="timeLabel" class="tc-readout kc-film-d1">00:00:00:00</span><button id="audioABtn" type="button" class="active" title="Listen to Cut A (1)">Audio A</button><button id="audioBBtn" type="button" title="Listen to Cut B (2)">Audio B</button></div></div></div></div>'
        '<div class="ab-bottom-grid"><div class="defects-panel kc-film kc-film-d2"><p class="section-label">Cut A notes</p><div id="defectsA" class="defects-box"></div></div><div class="defects-panel kc-film kc-film-d2"><p class="section-label">Cut B notes</p><div id="defectsB" class="defects-box"></div></div></div>'
        '<div class="vote-bar kc-film kc-film-d3"><span class="verdict-lead"><em>Blinded verdict</em> · select preferred grade</span><button id="voteABtn" type="button" class="vote-choice prefer">Prefer Cut A</button><button id="voteTieBtn" type="button" class="vote-choice">Tie</button><button id="voteBBtn" type="button" class="vote-choice prefer">Prefer Cut B</button><span class="vote-sep" aria-hidden="true"></span><button id="exportVotesBtn" type="button" class="quiet">Export votes</button></div><details id="abVotesDrawer" class="ab-votes-drawer kc-film kc-film-d2 hidden"><summary>Committed votes</summary><pre id="abVotesOut">[]</pre></details></section>'
    )


def _write_shared_fonts_css(root: Path) -> Path:
    fonts_path, fonts_bytes = root / SHARED_FONTS_CSS_NAME, build_brand_fonts_css().encode("utf-8")
    validated = _validate_artifact_path(str(fonts_path))
    if not (fonts_path.is_file() and fonts_path.read_bytes() == fonts_bytes):
        with _atomic_artifact(validated) as staged, _open_staged_writer(staged) as stream:
            stream.write(fonts_bytes)
    return fonts_path


def _live_src_for_bay(output_dir: Path) -> str:
    """The live-theme file URI, but only for the view that stays on this machine: Kinocut's own bay.

    A bay written to a directory someone named may be carried elsewhere and handed on, so it carries no
    local absolute path; the bay Kinocut keeps for itself follows the live theme.
    """
    from ..omarchy_native import live_theme_source
    from ..review_open import review_dir

    try:
        if output_dir.resolve() != review_dir().resolve():
            return ""
    except (OSError, RuntimeError):
        return ""
    return live_theme_source()


def _render_review_html(
    *, timeline_name: str, session_name: str | None, fonts_href: str | None = None, live_src: str = ""
) -> bytes:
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
        _REVIEW_JS.replace("__FILM_THEME_INIT_JS__", build_bath_inspector_js(live_src))
        .replace("__STANDBY_MSG__", json.dumps(STANDBY_PLACEHOLDER))
        .replace("__DEFAULT_TIMELINE__", json.dumps(timeline_name))
        .replace("__DEFAULT_SESSION__", json.dumps(session_name) if session_name is not None else "null")
    )
    style_head = (
        f'<link rel="stylesheet" href="{fonts_href}"/>\n<style>\n{build_all_states_css()}\n{_SURFACE_CSS}\n</style>'
        if fonts_href is not None
        else f"<style>\n{build_brand_fonts_css()}\n{build_all_states_css()}\n{_SURFACE_CSS}\n</style>"
    )
    doc = (
        f'<!doctype html>\n<html lang="en" data-kc-theme="{sys_id}" data-kc-mode="{pol}" data-kc-solid="{"true" if solid else "false"}">\n'
        '<head>\n<meta charset="utf-8"/>\n<meta name="viewport" content="width=device-width, initial-scale=1"/>\n'
        f"<title>Kinocut review</title>\n{style_head}\n</head>\n"
        '<body class="kc-weave">\n<div class="kc-bay-playhead" aria-hidden="true"></div><div class="kc-darkroom-plate" aria-hidden="true"></div><div class="kc-film-grain" aria-hidden="true"></div>\n'
        '<main class="shell">\n<header class="topbar">'
        f'<div class="brand"><span class="bath-index" data-kc-index="true">{spec.code}</span><div class="crest-well kc-film-d1">{get_lab_crest_svg(sys_id, 20)}</div>'
        f'<h1>{get_kinocut_wordmark_svg(15)}<span class="bay-tag">REVIEW BAY</span></h1>'
        f'<div class="status-pill kc-film-d1" role="status" aria-live="polite"><span id="topLed" class="kc-led" aria-hidden="true"></span><p id="status">Standby · waiting for cut</p></div></div>'
        f'<div class="topbar-right">{inspector}</div></header>\n'
        f"{_build_body_html()}\n</main>\n"
        '<footer class="bottom-rail kc-film kc-film-d3" aria-label="Session telemetry">\n'
        f'<div class="rail-group"><span id="railLed" class="kc-led" aria-hidden="true"></span><span id="railFormula" class="rail-strong">{spec.chemistry_formula}</span></div>\n'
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
    validated_html = _validate_artifact_path(str(html_path))
    fonts_path = _write_shared_fonts_css(root)
    payload = _render_review_html(
        timeline_name=timeline_name,
        session_name=None,
        fonts_href=SHARED_FONTS_CSS_NAME,
        live_src=_live_src_for_bay(root),
    )
    with _atomic_artifact(validated_html) as staged, _open_staged_writer(staged) as stream:
        stream.write(payload)
    return {
        "artifact_kind": "review_surface",
        "html_path": str(html_path.resolve()),
        "fonts_path": str(fonts_path.resolve()),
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
        a_src, b_src, r_a, r_b = (
            (base_src, cand_src, "baseline", "candidate")
            if secrets.randbelow(2) == 0
            else (cand_src, base_src, "candidate", "baseline")
        )
        commitment = _commitment_digest(salt, pair.pair_id, r_a, r_b)
        public_pairs.append(
            {
                "pair_id": pair.pair_id,
                "slot_a_src": a_src,
                "slot_b_src": b_src,
                "fps": float(pair.fps),
                "commitment_sha256": commitment,
                "asset_id": pair.asset_id,
                "stress_tags": list(pair.stress_tags),
            }
        )
        assignments[pair.pair_id] = {
            "A": r_a,
            "B": r_b,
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
    validated_html = _validate_artifact_path(str(html_path))
    fonts_path = _write_shared_fonts_css(root)
    payload = _render_review_html(
        timeline_name=timeline_name, session_name=session_name, fonts_href=SHARED_FONTS_CSS_NAME
    )
    with _atomic_artifact(validated_html) as staged, _open_staged_writer(staged) as stream:
        stream.write(payload)
    return {
        "artifact_kind": "blinded_ab_review_surface",
        "session_id": session_id,
        "html_path": str(html_path.resolve()),
        "fonts_path": str(fonts_path.resolve()),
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
