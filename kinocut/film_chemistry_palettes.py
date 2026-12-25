"""Static photochemical data tables, optical CSS, and Bath Inspector JS.

Pure data module backing :mod:`kinocut.film_chemistry_themes` (zero logic).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

ThemeSystemId = Literal["silver-halide", "ecn2-bath", "safelight-fixer"]
ThemePolarity = Literal["light", "dark"]
ThemePolarityPref = Literal["light", "dark", "auto"]

DEFAULT_FILM_CHEMISTRY_SYSTEM: ThemeSystemId = "safelight-fixer"
DEFAULT_POLARITY_PREF: ThemePolarityPref = "auto"
DEFAULT_PRESENCE: float = 0.68
MIN_PRESENCE: float = 0.35
MAX_PRESENCE: float = 1.0
DEFAULT_HALATION: float = 0.55
MIN_HALATION: float = 0.0
MAX_HALATION: float = 1.0
DEPTH_LEVELS: tuple[int, ...] = (0, 1, 2, 3, 4)
THEME_SYSTEM_IDS: tuple[ThemeSystemId, ...] = ("silver-halide", "ecn2-bath", "safelight-fixer")
VALID_POLARITIES: tuple[ThemePolarity, ...] = ("light", "dark")
VALID_POLARITY_PREFS: tuple[ThemePolarityPref, ...] = ("light", "dark", "auto")

SVG_NS_ENC = "http:%2F%2Fwww.w3.org%2F2000%2Fsvg"
FONT_BODY = "'Geist', 'SF Pro Text', system-ui, -apple-system, sans-serif"
FONT_MONO = "'JetBrains Mono', 'SF Mono', ui-monospace, monospace"
EASE_OUT = "cubic-bezier(0.16, 1, 0.3, 1)"
EASE_SPRING = "cubic-bezier(0.32, 0.72, 0, 1)"
FILM_BLUR_PX = 6
FILM_BLUR_PENDING_PX = 12

GRAIN_SVG_URI = (
    f"url(\"data:image/svg+xml,%3Csvg xmlns='{SVG_NS_ENC}' width='128' height='128'%3E"
    "%3Cfilter id='n'%3E%3CfeTurbulence type='fractalNoise' baseFrequency='0.86' numOctaves='2' "
    "stitchTiles='stitch'/%3E%3C/filter%3E%3Crect width='128' height='128' filter='url(%23n)' opacity='0.032'/%3E%3C/svg%3E\")"
)


@dataclass(frozen=True)
class DepthSpec:
    level: int
    name: str
    base_min: float
    span: float
    blur_px: int
    saturate_pct: int


@dataclass(frozen=True)
class PlateCone:
    shape: str
    position: str
    rgb: tuple[int, int, int]
    alpha: float
    stop_pct: int


@dataclass(frozen=True)
class PlateSpec:
    base_rgb: tuple[int, int, int]
    tint_rgb: tuple[int, int, int]
    tint_rgb_2: tuple[int, int, int]
    cones: tuple[PlateCone, ...]
    pattern_svg_uri: str
    corner_svg: str
    range_thumb_svg: str
    piping: str
    bezel_bg: str
    bezel_shadow: str
    meniscus_top: str
    meniscus_bottom: str
    sunken_shadow: str
    collar_px: int
    svg_tint_rgb: tuple[int, int, int]
    svg_max_alpha: float
    joinery_kind: str


DEPTH_SPECS: tuple[DepthSpec, ...] = (
    DepthSpec(0, "atmosphere", 0.06, 0.14, 6, 150),
    DepthSpec(1, "darkwell", 0.10, 0.16, 10, 155),
    DepthSpec(2, "tray", 0.14, 0.24, 18, 170),
    DepthSpec(3, "splicer", 0.20, 0.26, 24, 180),
    DepthSpec(4, "inspector", 0.38, 0.28, 32, 185),
)

# JSON table of system metadata (keeps formatted module compact & readable).
SYSTEM_META_JSON = """[
  {"id":"silver-halide","code":"01","short":"Halide","title":"Platinum & Selenium","role":"Gelatin-silver & selenium platinum glass","note":"Gelatin-silver emulsion, selenium toner, cool platinum quartz","formula":"AgBr · Gelatin-Silver · Na₂SeO₃","default_pol":"light","r_panel":8,"r_ctrl":6,"angle":132,"font_d":"'Instrument Serif', 'Iowan Old Style', Georgia, serif","fonts":"Instrument Serif / Geist / JetBrains Mono","crest":"M4 3h16v18H4zM7 6v2M7 11v2M7 16v2M17 6v2M17 11v2M17 16v2M10 8h4v8h-4z"},
  {"id":"ecn2-bath","code":"02","short":"ECN-2","title":"ECN-2 Vision3","role":"Vision3 500T dichroic coupler & cinema cyan","note":"Dichroic coupler glass, pale 18k champagne rim, cinema cyan & twilight violet","formula":"500T · Dichroic · Champagne / Cyan","default_pol":"light","r_panel":10,"r_ctrl":6,"angle":154,"font_d":"'Bricolage Grotesque', 'Geist', 'SF Pro Display', system-ui, sans-serif","fonts":"Bricolage Grotesque / Geist / JetBrains Mono","crest":"M12 3c4 4 7 7.2 7 11a7 7 0 0 1-14 0c0-3.8 3-7 7-11zm-3 11a3 3 0 0 0 6 0"},
  {"id":"safelight-fixer","code":"03","short":"Safelight","title":"650nm Laser Ruby","role":"650nm laser ruby & hypo-quartz glass","note":"Anodized pitch-obsidian, 650nm jewel laser ruby rim, hypo-quartz ice-teal","formula":"650nm Ortho · Thiosulfate Quartz","default_pol":"dark","r_panel":4,"r_ctrl":3,"angle":124,"font_d":"'Space Grotesk', 'Geist', 'SF Pro Display', system-ui, sans-serif","fonts":"Space Grotesk / Geist / JetBrains Mono","crest":"M6 3h12l3 3v12l-3 3H6l-3-3V6l3-3zm6 5a4 4 0 1 0 0 8 4 4 0 0 0 0-8z"}
]"""

PALETTE_DATA_JSON = """{
  "silver-halide:light":{"bg":"#f2f5f8 #f7f9fb #e5ebf0","surf":"#f7f9fb #edf2f6 #e3eaf0","film":["#c2d3de",0.12,"0.85 0.020 225"],"ink":"#0b1016 #24313f #3c4b5c","ctrl":"#164e63 #164e63 #1d6078 #f4f8fa","sem":"#d8f0e6 #0f4732 #f6ebd2 #5a3c08 #f7dde1 #701a28","h":[200,212,0.16],"sw":"#164e63 #6b93a6 #f2f5f8","w":0.09},
  "silver-halide:dark":{"bg":"#070a0e #0a0f15 #04070a","surf":"#0d141c #121c26 #172330","film":["#182b3a",0.14,"0.24 0.028 228"],"ink":"#f2f6fa #ccd6e2 #aab8c8","ctrl":"#b8dced #162834 #1f3747 #f2f6fa","sem":"#0e2920 #7ee2b8 #2b210e #f3d286 #30141a #f7a0ab","h":[202,214,0.18],"sw":"#b8dced #3b5668 #070a0e","w":0.09},
  "ecn2-bath:light":{"bg":"#f5f6f4 #fafbf9 #e8eae6","surf":"#fafbf9 #eef0ed #e4e7e2","film":["#bccac8",0.12,"0.84 0.014 175"],"ink":"#0c1015 #26303b #3f4a57","ctrl":"#154f57 #154f57 #1c646e #f7faf9","sem":"#d7eee4 #104630 #f5ebd1 #5a430e #f6dde0 #6e1b26","h":[185,42,0.16],"sw":"#154f57 #9a8248 #f5f6f4","w":0.085},
  "ecn2-bath:dark":{"bg":"#07090e #0a0e16 #04060a","surf":"#0d111a #121824 #18202f","film":["#1b2838",0.14,"0.23 0.026 248"],"ink":"#f4f6fa #cdd5e2 #abb5c6","ctrl":"#e5cfa0 #1b2630 #243340 #f4f6fa","sem":"#0e2920 #7ee2b8 #2b210e #f3d286 #30141a #f7a0ab","h":[180,42,0.18],"sw":"#e5cfa0 #5ec8c8 #07090e","w":0.085},
  "safelight-fixer:dark":{"bg":"#06070a #090b10 #030406","surf":"#0e1016 #13161e #181b24","film":["#221016",0.12,"0.20 0.022 252"],"ink":"#f4f5f8 #cfd3dc #adb3c0","ctrl":"#e6485e #261217 #351920 #f8f2f3","sem":"#0e2920 #7ee2b8 #2b210e #f3d286 #33121b #f796a4","h":[350,348,0.19],"sw":"#e6485e #5ab4c4 #06070a","w":0.095},
  "safelight-fixer:light":{"bg":"#f5f5f7 #fafafd #e6e6ec","surf":"#fafafd #ededf1 #e3e3e9","film":["#ccc0c6",0.12,"0.84 0.016 340"],"ink":"#0c0b10 #2a2833 #43404f","ctrl":"#991b32 #991b32 #b2223d #faf5f6","sem":"#d8f0e6 #0f4630 #f6ebd2 #5b3d08 #f8dae0 #761428","h":[350,346,0.15],"sw":"#991b32 #266c7a #f5f5f7","w":0.09}
}"""

PLATE_DATA_JSON = """{
  "silver-halide:dark":{"base":[7,10,14],"tints":[[13,20,28],[10,16,23]],"cones":[["ellipse 76% 42%","16% 18%",[24,118,162],0.18,62],["linear","128deg",[112,162,202],0.10,48],["ellipse 64% 48%","86% 78%",[16,86,124],0.14,64]],"pat":["#b8dced","#5ba4c4",0.08],"corner":["b8dced",0.58,""],"thumb":["0a1017","b8dced","f2f6fa"],"mid":"#7cb8d4","collar":2,"kind":"vernier-l-reticle"},
  "silver-halide:light":{"base":[242,245,248],"tints":[[247,249,251],[237,242,246]],"cones":[["ellipse 74% 44%","16% 16%",[134,186,210],0.28,62],["linear","130deg",[168,204,224],0.26,50],["ellipse 58% 48%","84% 78%",[255,255,255],0.56,56]],"pat":["#164e63","#6b93a6",0.11],"corner":["164e63",0.50,""],"thumb":["f2f5f8","164e63","164e63"],"mid":"#6b93a6","collar":2,"kind":"vernier-l-reticle"},
  "ecn2-bath:dark":{"base":[7,9,14],"tints":[[13,17,26],[10,13,21]],"cones":[["linear","124deg",[20,148,166],0.16,44],["ellipse 68% 52%","84% 72%",[92,68,172],0.19,60],["ellipse 58% 36%","20% 24%",[188,154,88],0.08,58]],"pat":["#e5cfa0","#5ec8c8",0.07],"corner":["e5cfa0",0.60,"5ec8c8"],"thumb":["0d111a","e5cfa0","5ec8c8"],"mid":"#9b86d4","collar":3,"kind":"capillary-meniscus"},
  "ecn2-bath:light":{"base":[245,246,244],"tints":[[250,251,249],[238,240,237]],"cones":[["ellipse 68% 48%","18% 18%",[134,198,200],0.28,60],["linear","132deg",[182,168,216],0.24,48],["ellipse 56% 42%","82% 72%",[216,192,140],0.28,58],["ellipse 52% 44%","52% 38%",[255,254,250],0.50,58]],"pat":["#154f57","#8b7236",0.11],"corner":["8b7236",0.56,"154f57"],"thumb":["f5f6f4","154f57","8b7236"],"mid":"#8b7236","collar":3,"kind":"capillary-meniscus"},
  "safelight-fixer:dark":{"base":[6,7,10],"tints":[[14,16,22],[10,11,16]],"cones":[["linear","126deg",[196,24,48],0.11,46],["ellipse 64% 48%","14% 82%",[18,108,128],0.08,60],["ellipse 58% 44%","86% 18%",[154,18,40],0.06,62]],"pat":["#e6485e","#5ab4c4",0.04],"corner":["adb3c0",0.56,"e6485e"],"thumb":["0e1016","e6485e","5ab4c4"],"mid":"#5ab4c4","collar":2,"kind":"guillotine-chamfer"},
  "safelight-fixer:light":{"base":[245,245,247],"tints":[[250,250,253],[237,237,241]],"cones":[["linear","128deg",[222,158,172],0.28,46],["ellipse 60% 48%","14% 82%",[140,196,208],0.26,58],["ellipse 50% 44%","50% 46%",[255,250,252],0.50,58]],"pat":["#991b32","#266c7a",0.11],"corner":["43404f",0.54,"991b32"],"thumb":["f5f5f7","991b32","266c7a"],"mid":"#266c7a","collar":2,"kind":"guillotine-chamfer"}
}"""

CREST_INNER: dict[ThemeSystemId, str] = {
    "silver-halide": '<circle cx="14" cy="14" r="11.5" stroke="currentColor" stroke-opacity="0.48" stroke-width="1.2"/><path d="M14 4.5l4.8 8.3h-9.6zM22.2 14l-4.8 8.3-4.8-8.3zM5.8 14l4.8-8.3 4.8 8.3z" stroke="currentColor" stroke-opacity="0.62" stroke-width="0.95"/><rect x="10.2" y="10.2" width="7.6" height="7.6" transform="rotate(45 14 14)" stroke="currentColor" stroke-width="1.25"/><circle cx="14" cy="14" r="2.1" fill="currentColor"/>',
    "ecn2-bath": '<circle cx="14" cy="14" r="11.5" stroke="currentColor" stroke-opacity="0.45" stroke-width="1.2"/><circle cx="14" cy="13" r="6.8" stroke="currentColor" stroke-opacity="0.82" stroke-width="1.2"/><path d="M5 15.5q4.5-3.2 9 0t9 0" stroke="currentColor" stroke-width="1.3" stroke-linecap="round"/><path d="M6.8 20.5h14.4" stroke="currentColor" stroke-width="2.2" stroke-linecap="round"/><circle cx="14" cy="10.5" r="1.6" fill="currentColor"/>',
    "safelight-fixer": '<path d="M9.5 2.5h9l7 7v9l-7 7h-9l-7-7v-9z" stroke="currentColor" stroke-opacity="0.58" stroke-width="1.2"/><circle cx="14" cy="14" r="5.2" stroke="currentColor" stroke-width="1.3"/><circle cx="14" cy="14" r="2" fill="currentColor"/><path d="M14 5.2v2.4M14 20.4v2.4M5.2 14h2.4M20.4 14h2.4" stroke="currentColor" stroke-width="1.15" stroke-linecap="round"/><rect x="6.5" y="7.5" width="2.2" height="3" rx="0.5" fill="currentColor" fill-opacity="0.85"/><rect x="19.3" y="17.5" width="2.2" height="3" rx="0.5" fill="currentColor" fill-opacity="0.85"/>',
}

OPTICAL_CSS = """
.kc-darkroom-plate{position:fixed;inset:0;z-index:0;pointer-events:none;overflow:hidden;background-color:var(--kc-plate-base,var(--kc-bg-void));background-image:var(--kc-plate-pattern),var(--kc-plate-cones);background-repeat:repeat,no-repeat;background-size:240px 180px,100% 100%}
.kc-film-grain{position:fixed;inset:0;z-index:1;pointer-events:none;background-image:var(--kc-grain);background-repeat:repeat;opacity:.85}
.kc-bezel{position:relative;padding:3px;border-radius:calc(var(--kc-radius) + 3px);background:transparent!important;box-shadow:var(--kc-bezel-shadow)}
.kc-bezel>.kc-film,.kc-bezel>.kc-bezel-core,.kc-bezel>.kc-film-surface{border-radius:var(--kc-radius)}
.kc-film-surface{position:relative;isolation:isolate;overflow:hidden;--kc-depth-alpha:clamp(0.14,calc(var(--kc-d2-min) + var(--kc-d2-span) * var(--kc-presence)),0.38);background:linear-gradient(155deg,rgb(var(--kc-depth-tint-rgb)/var(--kc-depth-alpha)),rgb(var(--kc-depth-tint-rgb-2)/max(0.08,calc(var(--kc-depth-alpha) - 0.07))));backdrop-filter:blur(18px) saturate(170%);-webkit-backdrop-filter:blur(18px) saturate(170%);border-radius:var(--kc-radius);box-shadow:inset 0 1px 0 var(--kc-meniscus-top),inset 0 -1px 0 var(--kc-meniscus-bottom),0 18px 46px rgb(0 0 0/.28)}
.kc-film-surface.kc-pending{backdrop-filter:blur(var(--kc-film-blur-pending)) saturate(178%);-webkit-backdrop-filter:blur(var(--kc-film-blur-pending)) saturate(178%)}
.kc-film-surface::after{content:"";position:absolute;inset:0;pointer-events:none;border-radius:inherit;padding:1px;background:var(--kc-piping);-webkit-mask:linear-gradient(#000 0 0) content-box,linear-gradient(#000 0 0);-webkit-mask-composite:xor;mask-composite:exclude;z-index:2}
.kc-film,.kc-film-d2,[data-kc-depth="2"]{--kc-depth-alpha:clamp(0.14,calc(var(--kc-d2-min) + var(--kc-d2-span) * var(--kc-presence)),0.38);background:linear-gradient(155deg,rgb(var(--kc-depth-tint-rgb)/var(--kc-depth-alpha)),rgb(var(--kc-depth-tint-rgb-2)/max(0.08,calc(var(--kc-depth-alpha) - 0.07))));backdrop-filter:blur(18px) saturate(170%);-webkit-backdrop-filter:blur(18px) saturate(170%);box-shadow:inset 0 1px 0 var(--kc-meniscus-top),inset 0 -1px 0 var(--kc-meniscus-bottom)}
.kc-film-d0,[data-kc-depth="0"]{--kc-depth-alpha:clamp(0.06,calc(var(--kc-d0-min) + var(--kc-d0-span) * var(--kc-presence)),0.20);background:rgb(var(--kc-depth-tint-rgb)/var(--kc-depth-alpha));backdrop-filter:blur(6px) saturate(150%);-webkit-backdrop-filter:blur(6px) saturate(150%)}
.kc-film-d1,[data-kc-depth="1"]{--kc-depth-alpha:clamp(0.10,calc(var(--kc-d1-min) + var(--kc-d1-span) * var(--kc-presence)),0.26);background:linear-gradient(160deg,rgb(var(--kc-depth-tint-rgb-2)/var(--kc-depth-alpha)),rgb(var(--kc-depth-tint-rgb)/max(0.06,calc(var(--kc-depth-alpha) - 0.05))));backdrop-filter:blur(10px) saturate(155%);-webkit-backdrop-filter:blur(10px) saturate(155%);box-shadow:var(--kc-sunken-shadow)}
.kc-film-d3,[data-kc-depth="3"]{--kc-depth-alpha:clamp(0.20,calc(var(--kc-d3-min) + var(--kc-d3-span) * var(--kc-presence)),0.46);background:linear-gradient(148deg,rgb(var(--kc-depth-tint-rgb)/var(--kc-depth-alpha)),rgb(var(--kc-depth-tint-rgb-2)/max(0.12,calc(var(--kc-depth-alpha) - 0.08))));backdrop-filter:blur(24px) saturate(180%);-webkit-backdrop-filter:blur(24px) saturate(180%)}
.kc-film-d4,[data-kc-depth="4"]{--kc-depth-alpha:clamp(0.38,calc(var(--kc-d4-min) + var(--kc-d4-span) * var(--kc-presence)),0.66);background:linear-gradient(142deg,rgb(var(--kc-depth-tint-rgb)/var(--kc-depth-alpha)),rgb(var(--kc-depth-tint-rgb-2)/max(0.24,calc(var(--kc-depth-alpha) - 0.10))));backdrop-filter:blur(32px) saturate(185%);-webkit-backdrop-filter:blur(32px) saturate(185%)}
[data-kc-mode="light"] .kc-film-d4,[data-kc-mode="light"] .kc-inspector-popover .kc-film-d4{background:linear-gradient(142deg,rgb(var(--kc-depth-tint-rgb)/.86),rgb(var(--kc-depth-tint-rgb-2)/.82));backdrop-filter:blur(36px) saturate(190%);-webkit-backdrop-filter:blur(36px) saturate(190%)}
.kc-film-surface>.kc-film{position:absolute;inset:0;pointer-events:none;z-index:0;border-radius:inherit;background:rgb(var(--kc-film-rgb)/var(--kc-film-alpha))}
.kc-film-surface>.kc-sheen,.kc-sheen{position:absolute;inset:0;pointer-events:none;z-index:2;border-radius:inherit;opacity:calc(var(--kc-halation) * var(--kc-sheen-strength) * 2.4);background:radial-gradient(ellipse 56% 26% at 22% 0%,hsl(var(--kc-sheen-hue) 52% 90%/.46),transparent 74%);transition:opacity 220ms var(--kc-ease-out)}
.kc-film-surface>.kc-emission{position:absolute;inset:0;pointer-events:none;z-index:3;border-radius:inherit;opacity:0;background:radial-gradient(circle 36px at 88% 16%,hsl(var(--kc-emission-hue) 74% 68%/.28),transparent 100%);transition:opacity 220ms var(--kc-ease-out)}
.kc-live>.kc-emission{opacity:1}.kc-film-surface>:not(.kc-film):not(.kc-sheen):not(.kc-emission){position:relative;z-index:4}
.kc-btn-glass,.kc-btn-primary{display:inline-flex;align-items:center;justify-content:center;gap:.45rem;min-height:44px;padding:.48rem .95rem;border:0;border-radius:var(--kc-radius-sm);color:var(--kc-text);font:500 .82rem var(--kc-font-body);cursor:pointer;background:rgb(var(--kc-glass-btn-rgb)/.08);backdrop-filter:blur(12px) saturate(155%);-webkit-backdrop-filter:blur(12px) saturate(155%);box-shadow:inset 0 1px 0 rgb(255 255 255/.20),0 0 0 1px var(--kc-line-strong),0 6px 18px rgb(0 0 0/.20);transition:transform 180ms var(--kc-ease-out),background 180ms var(--kc-ease-out),box-shadow 180ms var(--kc-ease-out)}
[data-kc-mode="light"] .kc-btn-glass,[data-kc-mode="light"] .kc-btn-primary{background:rgb(15 23 42/.06);box-shadow:inset 0 1px 0 rgb(255 255 255/.72),0 0 0 1px var(--kc-line-strong),0 4px 12px rgb(15 23 42/.08)}
.kc-btn-primary{background:rgb(var(--kc-accent-rgb)/.14);box-shadow:inset 0 1px 0 rgb(255 255 255/.24),0 0 0 1px var(--kc-accent),0 8px 22px rgb(0 0 0/.24)}
[data-kc-mode="light"] .kc-btn-primary{background:rgb(var(--kc-accent-rgb)/.10);box-shadow:inset 0 1px 0 rgb(255 255 255/.78),0 0 0 1px var(--kc-accent),0 4px 14px rgb(15 23 42/.09)}
.kc-btn-glass:hover,.kc-btn-primary:hover{transform:translateY(-1px);background:rgb(var(--kc-glass-btn-rgb)/.13)}
.kc-btn-primary:hover{background:rgb(var(--kc-accent-rgb)/.20)}
[data-kc-mode="light"] .kc-btn-glass:hover{background:rgb(15 23 42/.10)}
[data-kc-mode="light"] .kc-btn-primary:hover{background:rgb(var(--kc-accent-rgb)/.15)}
.kc-collar{border-bottom:var(--kc-collar-px) solid var(--kc-collar-accent)}[data-kc-theme="ecn2-bath"] .kc-collar,[data-kc-theme="ecn2-bath"] .topbar{border-bottom:3px solid var(--kc-collar-accent)}
.kc-tick-rail{height:10px;background-image:repeating-linear-gradient(90deg,var(--kc-line-strong) 0 1px,transparent 1px 6px),repeating-linear-gradient(90deg,var(--kc-accent) 0 1px,transparent 1px 24px);background-size:100% 5px,100% 10px;background-position:0 100%,0 100%;background-repeat:no-repeat;opacity:.72}[data-kc-theme="safelight-fixer"] .kc-tick-rail{opacity:.92}[data-kc-theme="silver-halide"] .topbar-rail,[data-kc-theme="ecn2-bath"] .topbar-rail,[data-kc-theme="silver-halide"] .kc-topbar-rail,[data-kc-theme="ecn2-bath"] .kc-topbar-rail{display:none}[data-kc-theme="silver-halide"] .topbar,[data-kc-theme="ecn2-bath"] .topbar,[data-kc-theme="silver-halide"] .kc-topbar,[data-kc-theme="ecn2-bath"] .kc-topbar{padding-bottom:.8rem}
.kc-corner-reticles{position:relative}.kc-corner-reticles::before{content:"";position:absolute;inset:4px;pointer-events:none;z-index:3;border:16px solid transparent;border-image:var(--kc-corner-svg) 16 / 16px stretch}
.kc-weave{background-image:var(--kc-weave);background-repeat:repeat}
.kc-range{-webkit-appearance:none;appearance:none;width:100%;height:4px;border-radius:2px;background:var(--kc-line-strong);cursor:pointer}.kc-range::-webkit-slider-thumb{-webkit-appearance:none;appearance:none;width:22px;height:22px;border:none;background:var(--kc-range-thumb-svg) center/contain no-repeat;cursor:grab;transition:transform 160ms var(--kc-ease-spring)}.kc-range::-webkit-slider-thumb:active{transform:scale(1.1);cursor:grabbing}.kc-range::-moz-range-thumb{width:22px;height:22px;border:none;background:var(--kc-range-thumb-svg) center/contain no-repeat;cursor:grab}
.kc-inspector-wrap{position:relative;display:inline-block}.kc-inspector-trigger{display:inline-flex;align-items:center;gap:.45rem;padding:.34rem .65rem;border-radius:var(--kc-radius-sm);border:0;color:var(--kc-text);font:.78rem var(--kc-font-mono);cursor:pointer;box-shadow:inset 0 1px 0 var(--kc-meniscus-top),0 0 0 1px var(--kc-line-strong);transition:transform 180ms var(--kc-ease-out),opacity 180ms var(--kc-ease-out)}.kc-inspector-trigger:hover{transform:translateY(-1px)}
.kc-swatches{display:inline-flex;gap:3px;align-items:center}.kc-swatch{width:9px;height:9px;border-radius:2px;box-shadow:inset 0 0 0 1px rgb(255 255 255/.28)}
.kc-inspector-popover{position:absolute;top:calc(100% + 8px);right:0;z-index:60;width:min(352px,calc(100vw - 24px));transform-origin:top right;transition:opacity 220ms var(--kc-ease-out),transform 220ms var(--kc-ease-spring)}.kc-inspector-popover[hidden]{display:none}
.kc-inspector-inner{padding:.9rem;display:flex;flex-direction:column;gap:.7rem}.kc-inspector-head{display:flex;align-items:center;justify-content:space-between;gap:.5rem}.kc-inspector-title{font:600 .85rem var(--kc-font-display);letter-spacing:-.01em;margin:0}.kc-inspector-cards{display:flex;flex-direction:column;gap:.45rem}
.kc-system-card{display:grid;grid-template-columns:auto 1fr auto;align-items:center;gap:.55rem;width:100%;text-align:left;padding:.5rem .6rem;border:0;border-radius:var(--kc-radius-sm);color:var(--kc-text);background:rgb(var(--kc-depth-tint-rgb-2)/.28);box-shadow:inset 0 0 0 1px var(--kc-line);cursor:pointer;transition:transform 180ms var(--kc-ease-out),opacity 180ms var(--kc-ease-out)}.kc-system-card[aria-pressed="true"]{background:rgb(var(--kc-accent-rgb)/.14);box-shadow:inset 0 1px 0 rgb(255 255 255/.20),inset 0 0 0 1.5px var(--kc-accent)}
.kc-system-meta{display:flex;flex-direction:column;gap:2px;min-width:0}.kc-system-name{font:600 .8rem var(--kc-font-body)}.kc-system-formula{font:.68rem var(--kc-font-mono);color:var(--kc-dim)}
.kc-seg-row{display:grid;grid-template-columns:repeat(3,1fr);gap:4px}.kc-seg-btn{padding:.34rem .45rem;border:0;border-radius:var(--kc-radius-sm);background:rgb(var(--kc-glass-btn-rgb)/.08);box-shadow:inset 0 0 0 1px var(--kc-line);color:var(--kc-text);font:.74rem var(--kc-font-mono);cursor:pointer}[data-kc-mode="light"] .kc-seg-btn{background:rgb(15 23 42/.06)}.kc-seg-btn[aria-pressed="true"]{background:rgb(var(--kc-accent-rgb)/.18);color:var(--kc-text);box-shadow:inset 0 1px 0 rgb(255 255 255/.22),inset 0 0 0 1px var(--kc-accent)}
.kc-slider-row{display:flex;flex-direction:column;gap:4px}.kc-slider-head{display:flex;justify-content:space-between;font:.72rem var(--kc-font-mono);color:var(--kc-muted)}
[data-kc-solid="true"] .kc-darkroom-plate{background-image:none!important;background-color:var(--kc-bg-void)!important}
[data-kc-solid="true"] .kc-film-grain,[data-kc-solid="true"] .kc-sheen,[data-kc-solid="true"] .kc-emission,[data-kc-solid="true"] .kc-film-surface>.kc-film,.kc-solid>.kc-film,.kc-solid>.kc-sheen,.kc-solid>.kc-emission{opacity:0!important;display:none!important}
[data-kc-solid="true"] .kc-film-surface,[data-kc-solid="true"] .kc-film,[data-kc-solid="true"] [data-kc-depth],[data-kc-solid="true"] .kc-bezel,.kc-solid{background:var(--kc-surface-1)!important;backdrop-filter:none!important;-webkit-backdrop-filter:none!important;box-shadow:0 0 0 1px var(--kc-line-strong)!important}
[data-kc-solid="true"] .kc-btn-glass,[data-kc-solid="true"] .kc-seg-btn[aria-pressed="true"]{background:var(--kc-surface-2)!important;backdrop-filter:none!important;-webkit-backdrop-filter:none!important}
[data-kc-solid="true"] .kc-btn-primary{background:var(--kc-action)!important;color:var(--kc-action-ink)!important;backdrop-filter:none!important;-webkit-backdrop-filter:none!important}
[data-kc-solid="true"] .kc-weave{background-image:none!important}
@media (prefers-reduced-transparency:reduce){.kc-darkroom-plate{background-image:none!important}.kc-film-grain,.kc-sheen,.kc-emission,.kc-film-surface>.kc-film{display:none!important}.kc-film-surface,.kc-film,[data-kc-depth],.kc-bezel,.kc-btn-glass,.kc-btn-primary{background:Canvas!important;color:CanvasText!important;backdrop-filter:none!important;-webkit-backdrop-filter:none!important;box-shadow:0 0 0 1px CanvasText!important}}
@media (prefers-reduced-motion:reduce){*,*::before,*::after{animation:none!important;transition:none!important}}[data-reduced-motion="true"] *,[data-reduced-motion="true"] *::before,[data-reduced-motion="true"] *::after{animation:none!important;transition:none!important}
@media (forced-colors:active){.kc-darkroom-plate{background-image:none!important}.kc-film-grain,.kc-sheen,.kc-emission,.kc-film-surface>.kc-film{display:none!important}.kc-film-surface,.kc-film,[data-kc-depth],.kc-bezel,.kc-btn-glass,.kc-btn-primary{background:Canvas!important;color:CanvasText!important;border:1px solid CanvasText!important;box-shadow:none!important}button,select,input,textarea{background:ButtonFace!important;color:ButtonText!important;border:1px solid ButtonText!important;box-shadow:none!important}.kc-weave{background-image:none!important}}
""".strip()

BATH_INSPECTOR_JS = """(function initFilmTheme(){
const VALID={'silver-halide':'light','ecn2-bath':'light','safelight-fixer':'dark'},LABELS={'silver-halide':'Halide','ecn2-bath':'ECN-2','safelight-fixer':'Safelight'};
const ALIAS={'01':'silver-halide','halide':'silver-halide','02':'ecn2-bath','ecn2':'ecn2-bath','03':'safelight-fixer','safelight':'safelight-fixer'};
const SWATCH={'silver-halide':{light:['#164e63','#6b93a6','#f2f5f8'],dark:['#b8dced','#3b5668','#070a0e']},'ecn2-bath':{light:['#154f57','#9a8248','#f5f6f4'],dark:['#e5cfa0','#5ec8c8','#07090e']},'safelight-fixer':{light:['#991b32','#266c7a','#f5f5f7'],dark:['#e6485e','#5ab4c4','#06070a']}};
const CREST={'silver-halide':__CREST_HALIDE__,'ecn2-bath':__CREST_ECN2__,'safelight-fixer':__CREST_SAFELIGHT__};
const normTheme=(v)=>{if(!v)return null;const k=String(v).trim().toLowerCase();return VALID[k]?k:(ALIAS[k]||null);};
const clamp=(v,lo,hi,fb)=>{if(v===null||v===undefined||v==='')return fb;const n=Number(v);return Number.isFinite(n)?Math.min(hi,Math.max(lo,n)):fb;};
const normMode=(v)=>(v==='light'||v==='dark'||v==='auto')?v:null;
const root=(typeof document!=='undefined'&&document.documentElement)?document.documentElement:null;if(!root||!root.dataset)return;
const store=(typeof localStorage!=='undefined')?localStorage:null,q=(typeof params!=='undefined'&&params&&params.get)?params:new URLSearchParams(typeof location!=='undefined'?location.search:'');
const readS=(k)=>{if(!store)return null;try{return store.getItem(k);}catch(_){return null;}},writeS=(k,v)=>{if(!store)return;try{store.setItem(k,v);}catch(_){}};
let sys=normTheme(q.get('theme'))||normTheme(readS('kinocut.theme.system'))||normTheme(root.dataset.kcTheme)||'safelight-fixer';
let pref=normMode(q.get('mode'))||normMode(readS('kinocut.theme.pref'))||normMode(readS('kinocut.theme.mode'))||normMode(root.dataset.kcMode)||'auto',solid=q.get('solid')||readS('kinocut.theme.solid');
let pres=clamp(q.get('presence')||readS('kinocut.theme.presence'),0.35,1.0,0.68),hala=clamp(q.get('halation')||readS('kinocut.theme.halation'),0.0,1.0,0.55);
const isSolid=solid==='true'||solid==='on'||solid==='1'||(solid==null&&root.dataset.kcSolid==='true');
const resolvePol=(t,p)=>{if(p==='light'||p==='dark')return p;if(typeof window!=='undefined'&&typeof window.matchMedia==='function'){try{return window.matchMedia('(prefers-color-scheme: dark)').matches?'dark':'light';}catch(_){}}return VALID[t]||'dark';};
function apply(t,p,s,pr,ha){
const pol=resolvePol(t,p);root.dataset.kcTheme=t;root.dataset.kcMode=pol;root.dataset.kcSolid=s?'true':'false';
if(root.style&&root.style.setProperty){root.style.setProperty('--kc-presence',pr.toFixed(2));root.style.setProperty('--kc-halation',ha.toFixed(2));}
if(typeof document.querySelectorAll==='function'){Array.from(document.querySelectorAll('[data-theme-id]')).forEach((el)=>{if(el.setAttribute)el.setAttribute('aria-pressed',el.dataset&&el.dataset.themeId===t?'true':'false');});Array.from(document.querySelectorAll('[data-mode-pref]')).forEach((el)=>{if(el.setAttribute)el.setAttribute('aria-pressed',el.dataset&&el.dataset.modePref===p?'true':'false');});}
const mBtn=document.getElementById('themeModeBtn');if(mBtn)mBtn.textContent=pol==='dark'?'Dark':'Light';
const tCrest=document.getElementById('kcTriggerCrest');if(tCrest&&CREST[t])tCrest.innerHTML=CREST[t];
const tName=document.getElementById('kcTriggerName');if(tName)tName.textContent=LABELS[t]||t;
const tSw=document.getElementById('kcTriggerSwatches');if(tSw&&SWATCH[t]&&SWATCH[t][pol])tSw.innerHTML='<span class="kc-swatches" aria-hidden="true">'+SWATCH[t][pol].map((c)=>'<span class="kc-swatch" style="background:'+c+'"></span>').join('')+'</span>';
const sBtn=document.getElementById('themeSolidBtn');if(sBtn&&sBtn.setAttribute)sBtn.setAttribute('aria-pressed',s?'true':'false');
const pSl=document.getElementById('kcPresenceSlider');if(pSl)pSl.value=pr.toFixed(2);const pVal=document.getElementById('kcPresenceVal');if(pVal)pVal.textContent=Math.round(pr*100)+'%';
const hSl=document.getElementById('kcHalationSlider');if(hSl)hSl.value=ha.toFixed(2);const hVal=document.getElementById('kcHalationVal');if(hVal)hVal.textContent=Math.round(ha*100)+'%';
writeS('kinocut.theme.system',t);writeS('kinocut.theme.pref',p);writeS('kinocut.theme.mode',pol);writeS('kinocut.theme.solid',s?'true':'false');writeS('kinocut.theme.presence',pr.toFixed(2));writeS('kinocut.theme.halation',ha.toFixed(2));sys=t;pref=p;pres=pr;hala=ha;}
apply(sys,pref,isSolid,pres,hala);
const pop=document.getElementById('kcInspectorPopover'),trig=document.getElementById('kcInspectorBtn'),setOpen=(open)=>{if(!pop||!trig)return;pop.hidden=!open;if(trig.setAttribute)trig.setAttribute('aria-expanded',open?'true':'false');};
if(trig&&trig.addEventListener)trig.addEventListener('click',(e)=>{e.stopPropagation();setOpen(pop?pop.hidden:false);});
if(typeof document.querySelectorAll==='function'){Array.from(document.querySelectorAll('[data-theme-id]')).forEach((el)=>{if(el.addEventListener)el.addEventListener('click',()=>apply(el.dataset.themeId,pref,root.dataset.kcSolid==='true',pres,hala));});Array.from(document.querySelectorAll('[data-mode-pref]')).forEach((el)=>{if(el.addEventListener)el.addEventListener('click',()=>apply(sys,el.dataset.modePref,root.dataset.kcSolid==='true',pres,hala));});}
const mBtn=document.getElementById('themeModeBtn');if(mBtn&&mBtn.addEventListener&&!trig)mBtn.addEventListener('click',()=>apply(sys,root.dataset.kcMode==='dark'?'light':'dark',root.dataset.kcSolid==='true',pres,hala));
const sBtn=document.getElementById('themeSolidBtn');if(sBtn&&sBtn.addEventListener)sBtn.addEventListener('click',()=>apply(sys,pref,root.dataset.kcSolid!=='true',pres,hala));
const pSl=document.getElementById('kcPresenceSlider');if(pSl&&pSl.addEventListener)pSl.addEventListener('input',()=>apply(sys,pref,root.dataset.kcSolid==='true',clamp(pSl.value,0.35,1.0,pres),hala));
const hSl=document.getElementById('kcHalationSlider');if(hSl&&hSl.addEventListener)hSl.addEventListener('input',()=>apply(sys,pref,root.dataset.kcSolid==='true',pres,clamp(hSl.value,0.0,1.0,hala)));
if(typeof document.addEventListener==='function'){document.addEventListener('click',(e)=>{if(pop&&!pop.hidden&&!pop.contains(e.target)&&(!trig||!trig.contains(e.target)))setOpen(false);});document.addEventListener('keydown',(e)=>{const tag=e.target&&e.target.tagName?e.target.tagName.toLowerCase():'';if(e.key==='Escape'&&pop&&!pop.hidden){setOpen(false);if(trig&&trig.focus)trig.focus();}else if((e.key==='b'||e.key==='B')&&!e.metaKey&&!e.ctrlKey&&!e.altKey&&tag!=='input'&&tag!=='textarea'&&tag!=='select'){if(pop&&trig)setOpen(pop.hidden);}});}
if(typeof window!=='undefined'&&typeof window.matchMedia==='function'){try{const mq=window.matchMedia('(prefers-color-scheme: dark)');if(mq&&mq.addEventListener)mq.addEventListener('change',()=>{if(pref==='auto')apply(sys,'auto',root.dataset.kcSolid==='true',pres,hala);});}catch(_){}}
})();"""
