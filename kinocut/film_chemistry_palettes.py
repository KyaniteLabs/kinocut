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
FONT_DISPLAY = "'New York', 'Iowan Old Style', 'Palatino', ui-serif, Georgia, serif"
FONT_BODY = "'Geist', 'Space Grotesk', 'SF Pro Text', -apple-system, BlinkMacSystemFont, sans-serif"
FONT_MONO = "'JetBrains Mono', 'SF Mono', ui-monospace, 'Menlo', 'Monaco', 'Cascadia Mono', 'Consolas', monospace"
EASE_OUT = "cubic-bezier(0.16, 1, 0.3, 1)"
EASE_SPRING = "cubic-bezier(0.32, 0.72, 0, 1)"
R_XS_PX = 8
R_SM_PX = 10
R_CARD_PX = 14
R_SHELL_PX = 20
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
    DepthSpec(0, "atmosphere", 0.06, 0.07, 4, 140),
    DepthSpec(1, "darkwell", 0.09, 0.07, 6, 145),
    DepthSpec(2, "tray", 0.13, 0.07, 8, 150),
    DepthSpec(3, "splicer", 0.24, 0.10, 14, 165),
    DepthSpec(4, "inspector", 0.62, 0.06, 12, 180),
)

# JSON table of system metadata (keeps formatted module compact & readable).
SYSTEM_META_JSON = """[
  {"id":"silver-halide","code":"01","short":"Halide","title":"Platinum & Selenium","role":"Gelatin-silver baryta & neutral selenium glass","note":"Gelatin-silver baryta paper, selenium-toned warm-slate charcoal","formula":"AgBr · Gelatin-Silver · Na₂SeO₃","default_pol":"light","r_panel":14,"r_ctrl":10,"angle":132,"font_d":"'New York', 'Iowan Old Style', 'Palatino', ui-serif, Georgia, serif","fonts":"New York / Geist / JetBrains Mono","crest":"M4 3h16v18H4zM7 6v2M7 11v2M7 16v2M17 6v2M17 11v2M17 16v2M10 8h4v8h-4z"},
  {"id":"ecn2-bath","code":"02","short":"ECN-2","title":"ECN-2 Vision3","role":"Vision3 500T tungsten-amber & cinema cyan","note":"Carbon-remjet slate, 18k tungsten-amber champagne & cinema cyan","formula":"500T · Remjet · Amber / Cyan","default_pol":"light","r_panel":14,"r_ctrl":10,"angle":154,"font_d":"'New York', 'Iowan Old Style', 'Palatino', ui-serif, Georgia, serif","fonts":"New York / Geist / JetBrains Mono","crest":"M12 3c4 4 7 7.2 7 11a7 7 0 0 1-14 0c0-3.8 3-7 7-11zm-3 11a3 3 0 0 0 6 0"},
  {"id":"safelight-fixer","code":"03","short":"Safelight","title":"650nm Laser Ruby","role":"650nm crimson-ruby & deep oxblood-obsidian","note":"Deep oxblood-obsidian, saturated 650nm crimson-ruby","formula":"650nm Ortho · Deep Oxblood Ruby","default_pol":"dark","r_panel":14,"r_ctrl":10,"angle":124,"font_d":"'New York', 'Iowan Old Style', 'Palatino', ui-serif, Georgia, serif","fonts":"New York / Geist / JetBrains Mono","crest":"M6 3h12l3 3v12l-3 3H6l-3-3V6l3-3zm6 5a4 4 0 1 0 0 8 4 4 0 0 0 0-8z"}
]"""

PALETTE_DATA_JSON = """{
  "silver-halide:light":{"bg":"#f3efe7 #faf7f1 #e6e0d4","surf":"#faf7f1 #f0ebe1 #e5dfd2","film":["#c8c1b4",0.10,"0.84 0.018 82"],"ink":"#141210 #26231f #48443d","ctrl":"#25394a #25394a #314b61 #f8f6f2","sem":"#ddd3c2 #1a1612 #efe8f6 #4b2360 #f7dde0 #6e1928","h":[40,42,0.14],"sw":"#25394a #9e9383 #f3efe7","w":0.08},
  "silver-halide:dark":{"bg":"#090a0d #0e1015 #050608","surf":"#101218 #161921 #1d212b","film":["#222630",0.12,"0.24 0.014 260"],"ink":"#f2f3f6 #e4e7ef #aeb3bf","ctrl":"#d8dde8 #202530 #2b3240 #f2f3f6","sem":"#17202a #c4d6e8 #231a2f #d8b8f5 #30141a #f59ca9","h":[220,36,0.15],"sw":"#d8dde8 #5a606c #090a0d","w":0.08},
  "ecn2-bath:light":{"bg":"#f4f1ea #faf8f2 #e8e3d6","surf":"#faf8f2 #f0ece2 #e6e0d2","film":["#c9c2b2",0.10,"0.84 0.020 84"],"ink":"#14120e #25221d #47433b","ctrl":"#14525c #14525c #1b6a77 #f8f6f0","sem":"#d7ecee #0d4750 #f7ead4 #5c3408 #f7dce0 #721828","h":[184,42,0.14],"sw":"#14525c #b08c46 #f4f1ea","w":0.08},
  "ecn2-bath:dark":{"bg":"#07090d #0b0f16 #040609","surf":"#0d121a #131a25 #1a2332","film":["#1c2732",0.12,"0.23 0.022 215"],"ink":"#f4f5f8 #e5e9f1 #b5bccb","ctrl":"#e6c786 #18282d #21373e #f4f5f8","sem":"#2a1e0f #f0cf88 #2d1f0e #f4c878 #31141a #f69ca8","h":[182,42,0.16],"sw":"#e6c786 #4dc4ca #07090d","w":0.08},
  "safelight-fixer:dark":{"bg":"#0a0507 #14090c #060304","surf":"#14090c #1e0d12 #281218","film":["#2e1018",0.12,"0.20 0.036 12"],"ink":"#f7f1f2 #eee3e6 #c5b3b8","ctrl":"#ff5774 #2f0e17 #411420 #faf2f4","sem":"#38111c #ffb8c6 #2d1a0d #f5c27a #3a0e19 #ff8aa0","h":[350,350,0.18],"sw":"#ff5774 #9c1a34 #0a0507","w":0.09},
  "safelight-fixer:light":{"bg":"#f4f0ee #faf7f5 #e7dfdc","surf":"#faf7f5 #f0e9e6 #e6dcd8","film":["#cbbdc0",0.10,"0.84 0.018 18"],"ink":"#170f11 #2b1d20 #4f3a3f","ctrl":"#8f162c #8f162c #aa1d37 #fbf5f6","sem":"#f4dde2 #7a1226 #f6e8d6 #5d310a #f9dce2 #7c1125","h":[350,348,0.14],"sw":"#8f162c #c28e96 #f4f0ee","w":0.085}
}"""

PLATE_DATA_JSON = """{
  "silver-halide:dark":{"base":[9,10,13],"tints":[[14,16,21],[10,11,15]],"cones":[["ellipse 76% 44%","16% 18%",[118,122,132],0.14,62],["linear","128deg",[146,140,132],0.10,48],["ellipse 64% 48%","86% 78%",[78,84,96],0.14,64]],"pat":["#d8dde8","#8b867d",0.0],"corner":["d8dde8",0.54,""],"thumb":["0e1015","d8dde8","f2f3f6"],"mid":"#8d93a1","collar":2,"kind":"vernier-l-reticle"},
  "silver-halide:light":{"base":[243,239,231],"tints":[[250,247,241],[236,230,219]],"cones":[["ellipse 74% 44%","16% 16%",[208,196,176],0.26,62],["linear","130deg",[224,218,206],0.22,50],["ellipse 58% 48%","84% 78%",[255,253,249],0.48,56]],"pat":["#25394a","#9e9383",0.0],"corner":["25394a",0.48,""],"thumb":["faf7f1","25394a","9e9383"],"mid":"#9e9383","collar":2,"kind":"vernier-l-reticle"},
  "ecn2-bath:dark":{"base":[7,9,13],"tints":[[12,15,21],[8,11,16]],"cones":[["ellipse 70% 42%","18% 18%",[77,196,202],0.08,56],["ellipse 64% 42%","84% 18%",[32,120,128],0.08,58],["ellipse 62% 44%","22% 26%",[236,164,76],0.07,56],["ellipse 78% 48%","50% 48%",[238,124,34],0.15,62]],"pat":["#e6c786","#4dc4ca",0.0],"corner":["e6c786",0.56,"4dc4ca"],"thumb":["0b0f16","e6c786","4dc4ca"],"mid":"#4dc4ca","collar":3,"kind":"capillary-meniscus"},
  "ecn2-bath:light":{"base":[244,241,234],"tints":[[250,248,242],[236,232,222]],"cones":[["ellipse 74% 52%","16% 16%",[228,190,118],0.32,64],["ellipse 56% 46%","82% 76%",[108,196,202],0.14,58],["linear","132deg",[255,253,248],0.42,50]],"pat":["#14525c","#b08c46",0.0],"corner":["b08c46",0.54,"14525c"],"thumb":["faf8f2","14525c","b08c46"],"mid":"#b08c46","collar":3,"kind":"capillary-meniscus"},
  "safelight-fixer:dark":{"base":[10,5,7],"tints":[[16,8,10],[11,5,7]],"cones":[["linear","126deg",[184,12,40],0.34,46],["ellipse 64% 48%","14% 82%",[142,10,31],0.28,60],["ellipse 58% 44%","86% 18%",[104,8,24],0.24,62]],"pat":["#ff5774","#9c1a34",0.0],"corner":["c5b3b8",0.52,"f04260"],"thumb":["14090c","f04260","ff5774"],"mid":"#9c1a34","collar":2,"kind":"guillotine-chamfer"},
  "safelight-fixer:light":{"base":[244,240,238],"tints":[[250,247,245],[238,231,228]],"cones":[["linear","128deg",[216,162,170],0.22,46],["ellipse 60% 48%","14% 82%",[234,218,214],0.22,58],["ellipse 50% 44%","50% 46%",[255,252,250],0.48,58]],"pat":["#8f162c","#c28e96",0.0],"corner":["4f3a3f",0.52,"8f162c"],"thumb":["faf7f5","8f162c","c28e96"],"mid":"#c28e96","collar":2,"kind":"guillotine-chamfer"}
}"""

CREST_INNER: dict[ThemeSystemId, str] = {
    "silver-halide": '<circle cx="14" cy="14" r="11.5" stroke="currentColor" stroke-opacity="0.48" stroke-width="1.2"/><path d="M14 4.5l4.8 8.3h-9.6zM22.2 14l-4.8 8.3-4.8-8.3zM5.8 14l4.8-8.3 4.8 8.3z" stroke="currentColor" stroke-opacity="0.62" stroke-width="0.95"/><rect x="10.2" y="10.2" width="7.6" height="7.6" transform="rotate(45 14 14)" stroke="currentColor" stroke-width="1.25"/><circle cx="14" cy="14" r="2.1" fill="currentColor"/>',
    "ecn2-bath": '<circle cx="14" cy="14" r="11.5" stroke="currentColor" stroke-opacity="0.45" stroke-width="1.2"/><circle cx="14" cy="13" r="6.8" stroke="currentColor" stroke-opacity="0.82" stroke-width="1.2"/><path d="M5 15.5q4.5-3.2 9 0t9 0" stroke="currentColor" stroke-width="1.3" stroke-linecap="round"/><path d="M6.8 20.5h14.4" stroke="currentColor" stroke-width="2.2" stroke-linecap="round"/><circle cx="14" cy="10.5" r="1.6" fill="currentColor"/>',
    "safelight-fixer": '<path d="M9.5 2.5h9l7 7v9l-7 7h-9l-7-7v-9z" stroke="currentColor" stroke-opacity="0.58" stroke-width="1.2"/><circle cx="14" cy="14" r="5.2" stroke="currentColor" stroke-width="1.3"/><circle cx="14" cy="14" r="2" fill="currentColor"/><path d="M14 5.2v2.4M14 20.4v2.4M5.2 14h2.4M20.4 14h2.4" stroke="currentColor" stroke-width="1.15" stroke-linecap="round"/><rect x="6.5" y="7.5" width="2.2" height="3" rx="0.5" fill="currentColor" fill-opacity="0.85"/><rect x="19.3" y="17.5" width="2.2" height="3" rx="0.5" fill="currentColor" fill-opacity="0.85"/>',
}

OPTICAL_CSS = """
.kc-darkroom-plate{position:fixed;inset:0;z-index:0;pointer-events:none;overflow:hidden;background-color:var(--kc-plate-base,var(--kc-bg-void));background-image:var(--kc-plate-cones);background-repeat:no-repeat;background-size:100% 100%}
.kc-ambient-bleed{position:absolute;inset:-10%;width:120%;height:120%;object-fit:cover;filter:blur(84px) saturate(185%) brightness(1.22);opacity:var(--kc-bleed-opacity,0.56);pointer-events:none;transition:opacity 260ms var(--kc-ease-out);-webkit-mask-image:linear-gradient(180deg,black 0%,black 48%,transparent 68%);mask-image:linear-gradient(180deg,black 0%,black 48%,transparent 68%)}
[data-kc-theme="safelight-fixer"][data-kc-mode="dark"] .kc-ambient-bleed{filter:blur(88px) grayscale(100%) sepia(100%) hue-rotate(308deg) saturate(340%) brightness(.62);opacity:.44}
[data-kc-theme="ecn2-bath"][data-kc-mode="dark"] .kc-ambient-bleed{filter:blur(88px) grayscale(100%) sepia(100%) hue-rotate(342deg) saturate(265%) brightness(.72);opacity:.24}
[data-kc-theme="silver-halide"][data-kc-mode="dark"] .kc-ambient-bleed{filter:blur(88px) saturate(35%) brightness(.90);opacity:.40}
[data-kc-mode="light"] .kc-ambient-bleed{mix-blend-mode:screen;opacity:.26;filter:blur(92px) saturate(165%) brightness(1.12)}
.kc-gate-spill{position:absolute;inset:0;width:100%;height:100%;z-index:0;pointer-events:none;transform:scaleY(-1);filter:blur(16px) saturate(190%) brightness(.82);opacity:.38;-webkit-mask-image:linear-gradient(180deg,black 0%,rgb(0 0 0/.20) 34%,transparent 64%);mask-image:linear-gradient(180deg,black 0%,rgb(0 0 0/.20) 34%,transparent 64%)}
[data-kc-theme="safelight-fixer"][data-kc-mode="dark"] .kc-gate-spill{filter:blur(16px) grayscale(100%) sepia(100%) hue-rotate(308deg) saturate(310%) brightness(.68);opacity:.42}
[data-kc-theme="ecn2-bath"][data-kc-mode="dark"] .kc-gate-spill{filter:blur(16px) sepia(42%) hue-rotate(346deg) saturate(205%) brightness(.84);opacity:.20}
[data-kc-mode="light"] .kc-gate-spill{opacity:0;display:none}
.kc-film-grain{position:fixed;inset:0;z-index:1;pointer-events:none;background-image:var(--kc-grain);background-repeat:repeat;opacity:.72}
.kc-bezel{position:relative;padding:3px;border-radius:var(--kc-r-shell);background:transparent;box-shadow:var(--kc-bezel-shadow)}
.kc-bezel>.kc-film,.kc-bezel>.kc-bezel-core,.kc-bezel>.kc-film-surface{border-radius:var(--kc-radius)}
.kc-film-surface{position:relative;isolation:isolate;overflow:hidden;--kc-depth-alpha:clamp(0.13,calc(var(--kc-d2-min) + var(--kc-d2-span) * var(--kc-presence)),0.20);background:linear-gradient(155deg,rgb(var(--kc-depth-tint-rgb)/var(--kc-depth-alpha)),rgb(var(--kc-depth-tint-rgb-2)/max(0.09,calc(var(--kc-depth-alpha) - 0.03))));backdrop-filter:blur(8px) saturate(150%);-webkit-backdrop-filter:blur(8px) saturate(150%);border-radius:var(--kc-radius);border:1px solid var(--kc-line);box-shadow:inset 0 1px 0 var(--kc-meniscus-top)}
.kc-film-surface.kc-pending{backdrop-filter:blur(var(--kc-film-blur-pending)) saturate(165%);-webkit-backdrop-filter:blur(var(--kc-film-blur-pending)) saturate(165%)}
.kc-film-surface::after{content:none;display:none}
.kc-film,.kc-film-d2,[data-kc-depth="2"]{--kc-depth-alpha:clamp(0.13,calc(var(--kc-d2-min) + var(--kc-d2-span) * var(--kc-presence)),0.20);background:linear-gradient(180deg,rgb(255 255 255/.10) 0%,transparent 28%),linear-gradient(155deg,rgb(var(--kc-depth-tint-rgb)/var(--kc-depth-alpha)),rgb(var(--kc-depth-tint-rgb-2)/max(0.09,calc(var(--kc-depth-alpha) - 0.03))));backdrop-filter:blur(8px) saturate(150%);-webkit-backdrop-filter:blur(8px) saturate(150%);box-shadow:inset 0 1px 0 var(--kc-meniscus-top),0 14px 34px rgb(0 0 0/.24)}
.kc-film-d0,[data-kc-depth="0"]{--kc-depth-alpha:clamp(0.06,calc(var(--kc-d0-min) + var(--kc-d0-span) * var(--kc-presence)),0.13);background:rgb(var(--kc-depth-tint-rgb)/var(--kc-depth-alpha));backdrop-filter:blur(4px) saturate(140%);-webkit-backdrop-filter:blur(4px) saturate(140%)}
.kc-film-d1,[data-kc-depth="1"]{--kc-depth-alpha:clamp(0.09,calc(var(--kc-d1-min) + var(--kc-d1-span) * var(--kc-presence)),0.16);background:linear-gradient(160deg,rgb(var(--kc-depth-tint-rgb-2)/var(--kc-depth-alpha)),rgb(var(--kc-depth-tint-rgb)/max(0.06,calc(var(--kc-depth-alpha) - 0.03))));backdrop-filter:blur(6px) saturate(145%);-webkit-backdrop-filter:blur(6px) saturate(145%);box-shadow:var(--kc-sunken-shadow)}
.kc-film-d3,[data-kc-depth="3"]{--kc-depth-alpha:clamp(0.24,calc(var(--kc-d3-min) + var(--kc-d3-span) * var(--kc-presence)),0.34);background:linear-gradient(180deg,rgb(255 255 255/.12) 0%,transparent 30%),linear-gradient(148deg,rgb(var(--kc-depth-tint-rgb)/var(--kc-depth-alpha)),rgb(var(--kc-depth-tint-rgb-2)/max(0.20,calc(var(--kc-depth-alpha) - 0.04))));backdrop-filter:blur(14px) saturate(165%);-webkit-backdrop-filter:blur(14px) saturate(165%);box-shadow:inset 0 1px 0 var(--kc-meniscus-top)}
.kc-film-d4,[data-kc-depth="4"]{--kc-dim:var(--kc-muted);--kc-depth-alpha:clamp(0.62,calc(var(--kc-d4-min) + var(--kc-d4-span) * var(--kc-presence)),0.68);background:linear-gradient(142deg,rgb(var(--kc-depth-tint-rgb)/var(--kc-depth-alpha)),rgb(var(--kc-depth-tint-rgb-2)/var(--kc-depth-alpha)));backdrop-filter:blur(12px) saturate(180%);-webkit-backdrop-filter:blur(12px) saturate(180%);box-shadow:inset 0 1px 0 var(--kc-meniscus-top),0 18px 46px rgb(0 0 0/.26)}
[data-kc-mode="light"] .kc-film-d4,[data-kc-mode="light"] [data-kc-depth="4"]{background:radial-gradient(ellipse 95% 75% at 24% 10%,rgb(255 252 245/.56),rgb(248 239 222/.36)),linear-gradient(142deg,rgb(253 249 240/.84),rgb(244 236 220/.80));backdrop-filter:blur(14px) saturate(165%) brightness(1.28);-webkit-backdrop-filter:blur(14px) saturate(165%) brightness(1.28);box-shadow:inset 0 1px 0 var(--kc-meniscus-top),0 16px 38px rgb(36 28 16/.14)}
.kc-film-surface>.kc-film{position:absolute;inset:0;pointer-events:none;z-index:0;border-radius:inherit;background:rgb(var(--kc-film-rgb)/var(--kc-film-alpha))}
@supports (background:oklch(50% .05 260)){.kc-film-surface>.kc-film{background:oklch(var(--kc-film-oklch)/var(--kc-film-alpha))}}
.kc-film-surface>.kc-sheen,.kc-sheen{position:absolute;inset:0;pointer-events:none;z-index:2;border-radius:inherit;opacity:calc(var(--kc-halation) * var(--kc-sheen-strength) * 2.0);background:radial-gradient(ellipse 56% 26% at 22% 0%,hsl(var(--kc-sheen-hue) 48% 92%/.42),transparent 74%);transition:opacity 220ms var(--kc-ease-out)}
.kc-film-surface>.kc-emission{position:absolute;inset:0;pointer-events:none;z-index:3;border-radius:inherit;opacity:0;background:radial-gradient(circle 36px at 88% 16%,hsl(var(--kc-emission-hue) 74% 68%/.26),transparent 100%);transition:opacity 220ms var(--kc-ease-out)}
.kc-live>.kc-emission{opacity:1}.kc-film-surface>:not(.kc-film):not(.kc-sheen):not(.kc-emission){position:relative;z-index:4}
.kc-btn-glass,.kc-btn-primary{display:inline-flex;align-items:center;justify-content:center;gap:.45rem;min-height:44px;padding:.48rem .95rem;border:1px solid var(--kc-line-strong);border-radius:var(--kc-radius-sm);color:var(--kc-text);font:500 .82rem var(--kc-font-body);cursor:pointer;background:rgb(var(--kc-glass-btn-rgb)/.08);backdrop-filter:blur(12px) saturate(155%);-webkit-backdrop-filter:blur(12px) saturate(155%);box-shadow:inset 0 1px 0 var(--kc-meniscus-top);transition:transform 180ms var(--kc-ease-out),background 180ms var(--kc-ease-out),border-color 180ms var(--kc-ease-out)}
[data-kc-mode="light"] .kc-btn-glass,[data-kc-mode="light"] .kc-btn-primary{background:rgb(15 23 42/.05)}
.kc-btn-primary{background:rgb(var(--kc-accent-rgb)/.14);border-color:var(--kc-accent)}
[data-kc-mode="light"] .kc-btn-primary{background:rgb(var(--kc-accent-rgb)/.10)}
.kc-btn-glass:hover,.kc-btn-primary:hover{transform:translateY(-1px);background:rgb(var(--kc-glass-btn-rgb)/.13)}
.kc-btn-primary:hover{background:rgb(var(--kc-accent-rgb)/.20)}
[data-kc-mode="light"] .kc-btn-glass:hover{background:rgb(15 23 42/.09)}
[data-kc-mode="light"] .kc-btn-primary:hover{background:rgb(var(--kc-accent-rgb)/.15)}
.kc-collar{border-bottom:1px solid var(--kc-line-strong)}[data-kc-theme="ecn2-bath"] .kc-collar,[data-kc-theme="ecn2-bath"] .topbar{border-bottom:1px solid var(--kc-collar-accent)}
.kc-tick-rail{height:0;overflow:hidden;background-image:none;border-image:none;opacity:0;pointer-events:none}
.kc-corner-reticles{position:relative}.kc-corner-reticles::before{content:none;display:none;background-image:none;border-image:none}
.kc-weave{background-image:var(--kc-weave);background-repeat:repeat}
.kc-range{-webkit-appearance:none;appearance:none;width:100%;height:5px;border-radius:3px;background:rgb(8 10 14/.78);box-shadow:inset 0 0 0 1px rgb(255 255 255/.42);cursor:pointer}[data-kc-mode="light"] .kc-range{background:rgb(72 56 34/.62);box-shadow:inset 0 0 0 1px rgb(255 253 248/.72)}.kc-range::-webkit-slider-thumb{-webkit-appearance:none;appearance:none;width:22px;height:22px;border:none;background:var(--kc-range-thumb-svg) center/contain no-repeat;cursor:grab;transition:transform 160ms var(--kc-ease-spring)}.kc-range::-webkit-slider-thumb:active{transform:scale(1.1);cursor:grabbing}.kc-range::-moz-range-thumb{width:22px;height:22px;border:none;background:var(--kc-range-thumb-svg) center/contain no-repeat;cursor:grab}
.kc-inspector-wrap{position:relative;display:inline-block}.kc-inspector-trigger{display:inline-flex;align-items:center;gap:.45rem;min-height:44px;padding:.34rem .76rem;border-radius:var(--kc-radius-sm);border:1px solid var(--kc-line-strong);color:var(--kc-text);font:500 .8rem var(--kc-font-body);cursor:pointer;box-shadow:inset 0 1px 0 var(--kc-meniscus-top);transition:transform 180ms var(--kc-ease-out),opacity 180ms var(--kc-ease-out)}.kc-inspector-trigger:hover{transform:translateY(-1px)}
.kc-swatches{display:inline-flex;gap:3px;align-items:center}.kc-swatch{width:9px;height:9px;border-radius:2px;box-shadow:inset 0 0 0 1px rgb(255 255 255/.28)}[data-kc-mode="light"] .kc-swatch{box-shadow:inset 0 0 0 1px rgb(20 18 14/.28)}
.kc-inspector-popover{position:absolute;top:calc(100% + 32px);right:0;z-index:60;width:min(352px,calc(100vw - 24px));transform-origin:top right;transition:opacity 220ms var(--kc-ease-out),transform 220ms var(--kc-ease-spring)}.kc-inspector-popover[hidden]{display:none}
.kc-inspector-inner{padding:.9rem;display:flex;flex-direction:column;gap:.7rem}.kc-inspector-head{display:flex;align-items:center;justify-content:space-between;gap:.5rem}.kc-inspector-title{font:600 .95rem var(--kc-font-display);letter-spacing:-.01em;margin:0}.kc-inspector-hint{font:400 .7rem/1 var(--kc-font-body);color:var(--kc-muted)}.kc-inspector-cards{display:flex;flex-direction:column;gap:.45rem}
.kc-system-card{display:grid;grid-template-columns:auto 1fr auto;align-items:center;gap:.55rem;width:100%;min-height:44px;text-align:left;padding:.5rem .6rem;border:1px solid var(--kc-line);border-radius:var(--kc-radius-sm);color:var(--kc-text);background:rgb(var(--kc-depth-tint-rgb-2)/.24);cursor:pointer;transition:transform 180ms var(--kc-ease-out),opacity 180ms var(--kc-ease-out)}.kc-system-card[aria-pressed="true"]{background:rgb(var(--kc-accent-rgb)/.14);border-color:var(--kc-accent);box-shadow:inset 0 1px 0 var(--kc-meniscus-top)}[data-kc-mode="light"] .kc-system-card[aria-pressed="true"],[data-kc-mode="light"] .kc-seg-btn[aria-pressed="true"]{background:rgb(196 152 74/.16)}
.kc-system-meta{display:flex;flex-direction:column;gap:2px;min-width:0}.kc-system-name{font:600 .82rem var(--kc-font-body)}.kc-system-formula{font:400 .69rem/1.2 var(--kc-font-body);color:var(--kc-muted);white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.kc-seg-row{display:grid;grid-template-columns:repeat(3,1fr);gap:4px}.kc-seg-btn{min-height:44px;padding:.34rem .45rem;border:1px solid var(--kc-line);border-radius:var(--kc-radius-sm);background:rgb(var(--kc-glass-btn-rgb)/.08);color:var(--kc-text);font:500 .76rem var(--kc-font-body);cursor:pointer}[data-kc-mode="light"] .kc-seg-btn{background:rgb(15 23 42/.05)}.kc-seg-btn[aria-pressed="true"]{background:rgb(var(--kc-accent-rgb)/.18);color:var(--kc-text);border-color:var(--kc-accent);box-shadow:inset 0 1px 0 var(--kc-meniscus-top)}.kc-solid-toggle{width:100%;display:flex;align-items:center;justify-content:space-between;padding:.34rem .7rem}.kc-solid-state{font:500 .72rem var(--kc-font-body);opacity:.9}
.kc-slider-row{display:flex;flex-direction:column;gap:4px}.kc-slider-head{display:flex;justify-content:space-between;font:500 .74rem var(--kc-font-body);color:var(--kc-muted)}
[data-kc-solid="true"] .kc-darkroom-plate{background-image:none!important;background-color:var(--kc-bg-void)!important}
[data-kc-solid="true"] .kc-ambient-bleed,[data-kc-solid="true"] .kc-gate-spill,[data-kc-solid="true"] .kc-film-grain,[data-kc-solid="true"] .kc-sheen,[data-kc-solid="true"] .kc-emission,[data-kc-solid="true"] .kc-film-surface>.kc-film,.kc-solid>.kc-film,.kc-solid>.kc-sheen,.kc-solid>.kc-emission{opacity:0!important;display:none!important}
[data-kc-solid="true"] .kc-film-surface,[data-kc-solid="true"] .kc-film,[data-kc-solid="true"] .kc-film-d0,[data-kc-solid="true"] .kc-film-d1,[data-kc-solid="true"] .kc-film-d2,[data-kc-solid="true"] .kc-film-d3,[data-kc-solid="true"] .kc-film-d4,[data-kc-solid="true"] [data-kc-depth],[data-kc-solid="true"] .kc-bezel,.kc-solid{background:var(--kc-surface-1)!important;backdrop-filter:none!important;-webkit-backdrop-filter:none!important;box-shadow:0 0 0 1px var(--kc-line-strong)!important}
[data-kc-solid="true"] .kc-btn-glass,[data-kc-solid="true"] .kc-seg-btn[aria-pressed="true"]{background:var(--kc-surface-2)!important;backdrop-filter:none!important;-webkit-backdrop-filter:none!important}
[data-kc-solid="true"] .kc-btn-primary{background:var(--kc-action)!important;color:var(--kc-action-ink)!important;backdrop-filter:none!important;-webkit-backdrop-filter:none!important}
[data-kc-solid="true"] .kc-weave{background-image:none!important}
@media (prefers-reduced-transparency:reduce){.kc-darkroom-plate{background-image:none!important}.kc-ambient-bleed,.kc-gate-spill,.kc-film-grain,.kc-sheen,.kc-emission,.kc-film-surface>.kc-film{display:none!important}.kc-film-surface,.kc-film,.kc-film-d0,.kc-film-d1,.kc-film-d2,.kc-film-d3,.kc-film-d4,[data-kc-depth],.kc-bezel,.kc-btn-glass,.kc-btn-primary,.kc-seg-btn,.kc-system-card{background:Canvas!important;color:CanvasText!important;backdrop-filter:none!important;-webkit-backdrop-filter:none!important;box-shadow:0 0 0 1px CanvasText!important}}
@media (prefers-reduced-motion:reduce){*,*::before,*::after{animation:none!important;transition:none!important}}[data-reduced-motion="true"] *,[data-reduced-motion="true"] *::before,[data-reduced-motion="true"] *::after{animation:none!important;transition:none!important}
input[type="checkbox"]{-webkit-appearance:none;appearance:none;width:14px;height:14px;flex:0 0 14px;margin:0;border-radius:4px;border:1px solid var(--kc-line-strong);background-color:rgb(var(--kc-depth-tint-rgb-2)/.32);display:inline-grid;place-content:center;cursor:pointer;vertical-align:middle}
input[type="checkbox"]:checked{background-color:var(--kc-accent);border-color:var(--kc-accent);background-image:url("data:image/svg+xml,%3Csvg xmlns='http:%2F%2Fwww.w3.org%2F2000%2Fsvg' viewBox='0 0 12 12' fill='none'%3E%3Cpath d='M2.5 6.2L5 8.7 9.5 3.5' stroke='%230b0d10' stroke-width='1.8' stroke-linecap='round' stroke-linejoin='round'/%3E%3C/svg%3E");background-repeat:no-repeat;background-position:center;background-size:10px 10px}
[data-kc-mode="light"] input[type="checkbox"]:checked{background-image:url("data:image/svg+xml,%3Csvg xmlns='http:%2F%2Fwww.w3.org%2F2000%2Fsvg' viewBox='0 0 12 12' fill='none'%3E%3Cpath d='M2.5 6.2L5 8.7 9.5 3.5' stroke='%23faf8f4' stroke-width='1.8' stroke-linecap='round' stroke-linejoin='round'/%3E%3C/svg%3E")}
@media (forced-colors:active){.kc-darkroom-plate{background-image:none!important}.kc-ambient-bleed,.kc-gate-spill,.kc-film-grain,.kc-sheen,.kc-emission,.kc-film-surface>.kc-film{display:none!important}.kc-film-surface,.kc-film,.kc-film-d0,.kc-film-d1,.kc-film-d2,.kc-film-d3,.kc-film-d4,[data-kc-depth],.kc-bezel,.kc-btn-glass,.kc-btn-primary,.kc-seg-btn,.kc-system-card{background:Canvas!important;color:CanvasText!important;backdrop-filter:none!important;-webkit-backdrop-filter:none!important;border:1px solid CanvasText!important;box-shadow:none!important}button,select,input,textarea{background:ButtonFace!important;color:ButtonText!important;border:1px solid ButtonText!important;box-shadow:none!important}input[type="checkbox"]{-webkit-appearance:auto!important;appearance:auto!important;background-image:none!important}.kc-weave{background-image:none!important}}
""".strip()

BATH_INSPECTOR_JS = """(function initFilmTheme(){
const VALID={'silver-halide':'light','ecn2-bath':'light','safelight-fixer':'dark'},LABELS={'silver-halide':'01 Halide','ecn2-bath':'02 ECN-2','safelight-fixer':'03 Safelight'};
const ALIAS={'01':'silver-halide','halide':'silver-halide','02':'ecn2-bath','ecn2':'ecn2-bath','03':'safelight-fixer','safelight':'safelight-fixer'};
const SWATCH={'silver-halide':{light:['#25394a','#9e9383','#f3efe7'],dark:['#d8dde8','#5a606c','#090a0d']},'ecn2-bath':{light:['#14525c','#b08c46','#f4f1ea'],dark:['#e6c786','#4dc4ca','#07090d']},'safelight-fixer':{light:['#8f162c','#c28e96','#f4f0ee'],dark:['#ff5774','#9c1a34','#0a0507']}};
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
const CODES={'silver-halide':'01','ecn2-bath':'02','safelight-fixer':'03'};
const EDGES={'silver-halide':'01 · AG-BR GELATIN-SILVER ◆ 24A','ecn2-bath':'02 · KODAK 5219 · ECN-2 500T ◆ 24A','safelight-fixer':'03 · ORTHO 650NM · SAFELIGHT ◆ 24A'};
const syncCrests=(t)=>{const svg=CREST[t];if(!svg)return;const tc=document.getElementById('kcTriggerCrest');if(tc)tc.innerHTML=svg;if(typeof document.querySelectorAll!=='function')return;Array.from(document.querySelectorAll('.crest-well svg')).forEach((el)=>{if(el.parentNode&&el.parentNode.innerHTML!==undefined){el.parentNode.innerHTML=svg;}else if(el.outerHTML!==undefined){el.outerHTML=svg;}});Array.from(document.querySelectorAll('[data-kc-crest]')).forEach((el)=>{if(el.tagName&&String(el.tagName).toLowerCase()==='svg'){if(el.outerHTML!==undefined)el.outerHTML=svg;}else{el.innerHTML=svg;}});Array.from(document.querySelectorAll('[data-kc-index]')).forEach((el)=>{el.textContent=CODES[t]||'03';});Array.from(document.querySelectorAll('[data-kc-edge-code]')).forEach((el)=>{el.textContent=EDGES[t]||EDGES['safelight-fixer'];});};
function apply(t,p,s,pr,ha){
const pol=resolvePol(t,p);root.dataset.kcTheme=t;root.dataset.kcMode=pol;root.dataset.kcSolid=s?'true':'false';
if(root.style&&root.style.setProperty){root.style.setProperty('--kc-presence',pr.toFixed(2));root.style.setProperty('--kc-halation',ha.toFixed(2));}
if(typeof document.querySelectorAll==='function'){Array.from(document.querySelectorAll('[data-theme-id]')).forEach((el)=>{if(el.setAttribute)el.setAttribute('aria-pressed',el.dataset&&el.dataset.themeId===t?'true':'false');});Array.from(document.querySelectorAll('[data-mode-pref]')).forEach((el)=>{if(el.setAttribute)el.setAttribute('aria-pressed',el.dataset&&el.dataset.modePref===p?'true':'false');});}
const mBtn=document.getElementById('themeModeBtn');if(mBtn)mBtn.textContent=pol==='dark'?'Dark':'Light';
syncCrests(t);
const tName=document.getElementById('kcTriggerName');if(tName)tName.textContent=LABELS[t]||t;
const tSw=document.getElementById('kcTriggerSwatches');if(tSw&&SWATCH[t]&&SWATCH[t][pol])tSw.innerHTML='<span class="kc-swatches" aria-hidden="true">'+SWATCH[t][pol].map((c)=>'<span class="kc-swatch" style="background:'+c+'"></span>').join('')+'</span>';
const sBtn=document.getElementById('themeSolidBtn');if(sBtn&&sBtn.setAttribute)sBtn.setAttribute('aria-pressed',s?'true':'false');const sSt=document.getElementById('kcSolidState');if(sSt)sSt.textContent=s?'On':'Off';
const pSl=document.getElementById('kcPresenceSlider');if(pSl)pSl.value=pr.toFixed(2);const pVal=document.getElementById('kcPresenceVal');if(pVal)pVal.textContent=Math.round(pr*100)+'%';
const hSl=document.getElementById('kcHalationSlider');if(hSl)hSl.value=ha.toFixed(2);const hVal=document.getElementById('kcHalationVal');if(hVal)hVal.textContent=Math.round(ha*100)+'%';
writeS('kinocut.theme.system',t);writeS('kinocut.theme.pref',p);writeS('kinocut.theme.mode',pol);writeS('kinocut.theme.solid',s?'true':'false');writeS('kinocut.theme.presence',pr.toFixed(2));writeS('kinocut.theme.halation',ha.toFixed(2));sys=t;pref=p;pres=pr;hala=ha;}
function initBleed(){if(typeof document.querySelector!=='function'||typeof document.createElement!=='function')return;const plate=document.querySelector('.kc-darkroom-plate');if(!plate)return;let cv=plate.querySelector('.kc-ambient-bleed');if(!cv){cv=document.createElement('canvas');cv.className='kc-ambient-bleed';cv.width=64;cv.height=36;if(cv.setAttribute)cv.setAttribute('aria-hidden','true');if(plate.insertBefore)plate.insertBefore(cv,plate.firstChild||null);else if(plate.appendChild)plate.appendChild(cv);}let ctx=null;try{ctx=cv.getContext&&cv.getContext('2d');}catch(_){ctx=null;}const deck=document.querySelector('.cinema-deck,.vote-bar,.kc-deck-card');let scv=null,sctx=null;if(deck){scv=deck.querySelector('.kc-gate-spill');if(!scv){scv=document.createElement('canvas');scv.className='kc-gate-spill';scv.width=64;scv.height=20;if(scv.setAttribute)scv.setAttribute('aria-hidden','true');if(deck.insertBefore)deck.insertBefore(scv,deck.firstChild||null);else if(deck.appendChild)deck.appendChild(scv);}try{sctx=scv.getContext&&scv.getContext('2d');}catch(_){sctx=null;}}if(!ctx&&!sctx)return;let last=0,drawn=false;const reduced=()=>{if(typeof window==='undefined'||typeof window.matchMedia!=='function')return false;try{return window.matchMedia('(prefers-reduced-motion: reduce)').matches;}catch(_){return false;}};const draw=(m,force)=>{if(!m)return;const now=Date.now();if(!force&&now-last<250)return;if(reduced()&&drawn&&!force)return;try{const isVid=m.tagName&&String(m.tagName).toLowerCase()==='video';const ok=isVid?(m.readyState>=2):(m.complete&&m.naturalWidth>0);if(!ok)return;if(ctx)ctx.drawImage(m,0,0,64,36);if(sctx){const vw=isVid?m.videoWidth:m.naturalWidth,vh=isVid?m.videoHeight:m.naturalHeight;if(vw>0&&vh>0)sctx.drawImage(m,0,Math.floor(vh*0.6),vw,Math.max(1,Math.floor(vh*0.4)),0,0,64,20);else sctx.drawImage(m,0,0,64,20);}last=now;drawn=true;}catch(_){}};const bind=()=>{const vid=document.querySelector('video');const img=document.querySelector('img.hero-poster');const src=vid||img;if(!src)return;if(src.addEventListener){if(src.tagName&&String(src.tagName).toLowerCase()==='video'){src.addEventListener('loadeddata',()=>draw(src,true));src.addEventListener('seeked',()=>draw(src,true));if(!reduced())src.addEventListener('timeupdate',()=>draw(src,false));}else{src.addEventListener('load',()=>draw(src,true));}}draw(src,true);};if(document.readyState==='loading'&&document.addEventListener)document.addEventListener('DOMContentLoaded',bind);else bind();}
apply(sys,pref,isSolid,pres,hala);initBleed();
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
