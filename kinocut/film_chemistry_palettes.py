"""Static photochemical data tables, optical CSS, and Bath Inspector JS.

Pure data module backing :mod:`kinocut.film_chemistry_themes` (zero logic).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

ThemeSystemId = Literal["silver-halide", "ecn2-bath", "safelight-fixer"]
ThemePolarity = Literal["light", "dark"]
ThemePolarityPref = Literal["light", "dark", "auto"]

DEFAULT_FILM_CHEMISTRY_SYSTEM: ThemeSystemId = "ecn2-bath"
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
FONT_DISPLAY = "'Space Grotesk', 'Plus Jakarta Sans', system-ui, -apple-system, sans-serif"
FONT_BODY = "'Plus Jakarta Sans', 'Space Grotesk', system-ui, -apple-system, BlinkMacSystemFont, sans-serif"
FONT_MONO = "'JetBrains Mono', 'SF Mono', ui-monospace, 'Menlo', 'Monaco', 'Cascadia Mono', 'Consolas', monospace"
EASE_OUT = "cubic-bezier(0.22, 1, 0.36, 1)"
EASE_SPRING = "cubic-bezier(0.32, 0.72, 0, 1)"
R_XS_PX = 4
R_SM_PX = 5
R_CARD_PX = 8
R_SHELL_PX = 10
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

# Approved Chakra Petch Bold 700 glyph outlines from assets/kinocut-wordmark.svg (HarfBuzz native kerning).
WORDMARK_KINO_PATHS = (
    '<path d="M65 700H201V407H307L476 700H629L424 351L646 0H490L306 291H201V0H65Z" transform="translate(0 0)"/>'
    '<path d="M70 700H206V0H70Z" transform="translate(651 0)"/>'
    '<path d="M65 700H187L499 225H501V700H632V0H510L198 474H196V0H65Z" transform="translate(927 0)"/>'
    '<path d="M55 115V585L170 700H530L645 585V115L530 0H170ZM458 116 509 167V533L458 584H242L191 533V167L242 116Z" transform="translate(1624 0)"/>'
)
WORDMARK_CUT_PATHS = (
    '<path d="M55 115V585L170 700H512L625 587V480H489V537L442 584H242L191 533V167L242 116H442L489 163V220H625V113L512 0H170Z" transform="translate(2324 0)"/>'
    '<path d="M65 120V700H201V167L252 116H448L499 167V700H635V120L515 0H185Z" transform="translate(2979 0)"/>'
    '<path d="M224 585H15V700H569V585H360V0H224Z" transform="translate(3679 0)"/>'
)

# JSON table of system metadata (keeps formatted module compact & readable).
SYSTEM_META_JSON = """[
  {"id":"silver-halide","code":"01","short":"Calcite","title":"Silver & Calcite","role":"Native silver & optical calcite double-refraction glass","note":"Cool graphite-silver & water-clear Iceland spar optical calcite","formula":"Ag · CaCO₃ · Optical Calcite","default_pol":"light","r_panel":8,"r_ctrl":5,"angle":132,"font_d":"'Space Grotesk', 'Plus Jakarta Sans', system-ui, -apple-system, sans-serif","fonts":"Space Grotesk / Plus Jakarta Sans / JetBrains Mono","crest":"M4 3.5h15.5l2.5 2.5-2.5 2.5H7.5V11L4 7.5zm0 17L7.5 17v2.5h12l2.5 2.5-2.5 2.5H4zM4.5 14L19 9.2v9.6z"},
  {"id":"ecn2-bath","code":"02","short":"Edit Bay","title":"Edit Bay Basalt","role":"Kinocut NLE edit bay on basalt with cyan/amber/magenta signals","note":"Kyanite basalt void, cyan live schematics, amber verified receipts, magenta human gate","formula":"Basalt · Cyan / Amber / Magenta","default_pol":"dark","r_panel":8,"r_ctrl":5,"angle":154,"font_d":"'Space Grotesk', 'Plus Jakarta Sans', system-ui, -apple-system, sans-serif","fonts":"Space Grotesk / Plus Jakarta Sans / JetBrains Mono","crest":"M4 3.5h15.5l2.5 2.5-2.5 2.5H7.5V11L4 7.5zm0 17L7.5 17v2.5h12l2.5 2.5-2.5 2.5H4zM4.5 14L19 9.2v9.6z"},
  {"id":"safelight-fixer","code":"03","short":"Safelight","title":"650nm Finishing Bay","role":"650nm finishing darkroom on basalt with gate-magenta & amber receipts","note":"Deep finishing-bay basalt-oxblood, 650nm gate-magenta & amber receipts","formula":"650nm · Basalt / Gate Magenta","default_pol":"dark","r_panel":8,"r_ctrl":5,"angle":124,"font_d":"'Space Grotesk', 'Plus Jakarta Sans', system-ui, -apple-system, sans-serif","fonts":"Space Grotesk / Plus Jakarta Sans / JetBrains Mono","crest":"M4 3.5h15.5l2.5 2.5-2.5 2.5H7.5V11L4 7.5zm0 17L7.5 17v2.5h12l2.5 2.5-2.5 2.5H4zM4.5 14L19 9.2v9.6z"}
]"""

PALETTE_DATA_JSON = """{
  "silver-halide:light":{"bg":"#f2f6f7 #f8fbfc #e3ecef","surf":"#f8fbfc #edf3f5 #e1eaee","film":["#b8ccd2",0.10,"0.85 0.018 215"],"ink":"#0c181e #1a2931 #344750","ctrl":"#0d5864 #0d5864 #136f7e #f7fbfc","sem":"#d4efe5 #0a4d36 #f5e9c8 #5c3c06 #f8dce4 #7c1332","sig":"#0b5c69 #6e4806 #8f163b #0b573d","h":[190,195,0.13],"sw":"#0d5864 #5fb8c4 #f2f6f7","w":0.05},
  "silver-halide:dark":{"bg":"#06090d #0b1016 #030508","surf":"#0c1219 #111923 #17222f","film":["#1c2a36",0.12,"0.24 0.018 225"],"ink":"#f0f6fa #deebf3 #b6c8d6","ctrl":"#bfeef5 #182732 #223644 #f0f6fa","sem":"#0e2620 #5ee0b1 #28200c #f0d06c #2d111c #ff8aa8","sig":"#4fd6e4 #e9c960 #ff759c #4ecf9f","h":[190,195,0.15],"sw":"#bfeef5 #4fd6e4 #06090d","w":0.05},
  "ecn2-bath:light":{"bg":"#f1f4f6 #f8fafb #e3e9ee","surf":"#f8fafb #ecf1f4 #e0e7ec","film":["#b9c7d1",0.10,"0.84 0.018 230"],"ink":"#0a131a #192630 #33434f","ctrl":"#0b5966 #0b5966 #116f7f #f7fafb","sem":"#d4efe5 #0a4d36 #f5e9c8 #5c3c06 #f8dce4 #7c1332","sig":"#0b5966 #6e4806 #8f163b #0b573d","h":[187,190,0.13],"sw":"#0b5966 #b08218 #c42858","w":0.05},
  "ecn2-bath:dark":{"bg":"#030508 #070b10 #020305","surf":"#0a1018 #0d1620 #121c28","film":["#162432",0.12,"0.23 0.024 230"],"ink":"#eef4f8 #dde8f0 #b3c5d3","ctrl":"#4fd6e4 #11242e #183340 #eef4f8","sem":"#0d2620 #4ecf9f #261f0c #e9c960 #2b101b #ff85a6","sig":"#4fd6e4 #e9c960 #ff759c #4ecf9f","h":[187,190,0.16],"sw":"#4fd6e4 #e9c960 #e85682","w":0.05},
  "safelight-fixer:dark":{"bg":"#080407 #11080d #050204","surf":"#12090e #1b0d15 #24121c","film":["#2b111e",0.12,"0.20 0.036 355"],"ink":"#f6f0f3 #eadfe4 #c8b6c2","ctrl":"#ff6188 #2d0e1a #3f1425 #faf2f5","sem":"#0e251f #58dca9 #2a1e0c #efd06d #38101e #ff94af","sig":"#4fd6e4 #e9c960 #ff6188 #4ecf9f","h":[346,348,0.17],"sw":"#ff6188 #e9c960 #080407","w":0.05},
  "safelight-fixer:light":{"bg":"#f5f1f3 #fbf8f9 #e8dfe3","surf":"#fbf8f9 #f1eaed #e6dce0","film":["#cbbcc3",0.10,"0.84 0.018 355"],"ink":"#160d12 #281920 #46313c","ctrl":"#8f1537 #8f1537 #aa1b43 #fbf5f7","sem":"#d5efe5 #0a4d36 #f5e8c8 #5c3b06 #f8dce4 #7a1230","sig":"#0b5966 #6e4806 #8f1537 #0b573d","h":[346,348,0.13],"sw":"#8f1537 #b08218 #f5f1f3","w":0.05}
}"""

PLATE_DATA_JSON = """{
  "silver-halide:dark":{"base":[6,9,13],"tints":[[11,16,22],[8,12,17]],"cones":[["ellipse 76% 44%","16% 18%",[143,201,210],0.11,62],["linear","128deg",[180,220,228],0.07,48],["ellipse 64% 48%","86% 78%",[79,214,228],0.09,64]],"pat":["#bfeef5","#4fd6e4",0.0],"corner":["bfeef5",0.54,"4fd6e4"],"thumb":["0b1016","bfeef5","4fd6e4"],"mid":"#4fd6e4","collar":2,"kind":"vernier-l-reticle"},
  "silver-halide:light":{"base":[242,246,247],"tints":[[248,251,252],[234,242,245]],"cones":[["ellipse 74% 44%","16% 16%",[168,228,236],0.22,62],["linear","130deg",[214,234,240],0.22,50],["ellipse 58% 48%","84% 78%",[255,255,255],0.48,56]],"pat":["#0d5864","#5fb8c4",0.0],"corner":["0d5864",0.48,""],"thumb":["f8fbfc","0d5864","5fb8c4"],"mid":"#5fb8c4","collar":2,"kind":"vernier-l-reticle"},
  "ecn2-bath:dark":{"base":[3,5,8],"tints":[[10,16,24],[7,11,16]],"cones":[["ellipse 72% 44%","16% 16%",[79,214,228],0.11,58],["ellipse 64% 44%","86% 18%",[10,111,173],0.12,60],["ellipse 68% 46%","82% 82%",[233,201,96],0.08,60]],"pat":["#4fd6e4","#e9c960",0.0],"corner":["4fd6e4",0.56,"e9c960"],"thumb":["070b10","4fd6e4","e9c960"],"mid":"#0a6fad","collar":2,"kind":"capillary-meniscus"},
  "ecn2-bath:light":{"base":[241,244,246],"tints":[[248,250,251],[233,239,243]],"cones":[["ellipse 74% 50%","16% 16%",[126,214,226],0.20,62],["ellipse 58% 46%","84% 78%",[233,201,96],0.16,58],["linear","132deg",[255,255,255],0.45,50]],"pat":["#0b5966","#b08218",0.0],"corner":["0b5966",0.52,"b08218"],"thumb":["f8fafb","0b5966","b08218"],"mid":"#4a7c8c","collar":2,"kind":"capillary-meniscus"},
  "safelight-fixer:dark":{"base":[8,4,7],"tints":[[16,8,13],[10,5,9]],"cones":[["linear","126deg",[176,16,58],0.30,46],["ellipse 64% 48%","14% 82%",[138,12,44],0.26,60],["ellipse 58% 44%","86% 18%",[96,10,32],0.22,62]],"pat":["#ff6188","#a81842",0.0],"corner":["c8b6c2",0.52,"ff6188"],"thumb":["11080d","ff6188","e9c960"],"mid":"#a81842","collar":2,"kind":"guillotine-chamfer"},
  "safelight-fixer:light":{"base":[245,241,243],"tints":[[251,248,249],[238,231,235]],"cones":[["linear","128deg",[218,162,178],0.20,46],["ellipse 60% 48%","14% 82%",[234,218,224],0.22,58],["ellipse 50% 44%","50% 46%",[255,253,254],0.48,58]],"pat":["#8f1537","#c48a9c",0.0],"corner":["46313c",0.52,"8f1537"],"thumb":["fbf8f9","8f1537","c48a9c"],"mid":"#c48a9c","collar":2,"kind":"guillotine-chamfer"}
}"""

_KC_MARK_BASE = (
    '<path d="M4 3.5h15.5l2.5 2.5-2.5 2.5H7.5V11L4 7.5z" stroke="currentColor" stroke-opacity="0.88" stroke-width="1.15" stroke-linejoin="round"/>'
    '<path d="M4 20.5L7.5 17v2.5h12l2.5 2.5-2.5 2.5H4z" stroke="currentColor" stroke-opacity="0.88" stroke-width="1.15" stroke-linejoin="round"/>'
    '<rect x="7.5" y="4.8" width="2.2" height="2.4" rx="0.4" fill="currentColor" fill-opacity="0.55"/>'
    '<rect x="11.5" y="4.8" width="2.2" height="2.4" rx="0.4" fill="currentColor" fill-opacity="0.55"/>'
    '<rect x="15.5" y="4.8" width="2.2" height="2.4" rx="0.4" fill="currentColor" fill-opacity="0.55"/>'
    '<rect x="7.5" y="20.8" width="2.2" height="2.4" rx="0.4" fill="currentColor" fill-opacity="0.55"/>'
    '<rect x="11.5" y="20.8" width="2.2" height="2.4" rx="0.4" fill="currentColor" fill-opacity="0.55"/>'
    '<rect x="15.5" y="20.8" width="2.2" height="2.4" rx="0.4" fill="currentColor" fill-opacity="0.55"/>'
    '<path d="M4.5 14L19 9.2v9.6z" stroke="currentColor" stroke-width="1.25" stroke-linejoin="round"/>'
    '<path d="M4.5 14H19" stroke="var(--kc-cyan,currentColor)" stroke-opacity="0.9" stroke-width="1.05"/>'
    '<rect x="19" y="8.2" width="3" height="11.6" rx="1" stroke="currentColor" stroke-width="1.15"/>'
    '<ellipse cx="23.4" cy="14" rx="2.1" ry="6.4" stroke="var(--kc-amber,currentColor)" stroke-opacity="0.9" stroke-width="1.2"/>'
)

CREST_INNER: dict[ThemeSystemId, str] = {
    "silver-halide": _KC_MARK_BASE
    + '<path d="M5.9 14L18.4 10.2" stroke="var(--kc-cyan,currentColor)" stroke-opacity="0.55" stroke-width="0.9"/>',
    "ecn2-bath": _KC_MARK_BASE + '<circle cx="23.4" cy="14" r="1.2" fill="var(--kc-cyan,currentColor)"/>',
    "safelight-fixer": _KC_MARK_BASE
    + '<path d="M4 3.5h15.5M4 24.5h15.5" stroke="var(--kc-magenta,currentColor)" stroke-opacity="0.82" stroke-width="1.2"/>',
}

OPTICAL_CSS = """
.kc-darkroom-plate{position:fixed;inset:0;z-index:0;pointer-events:none;overflow:hidden;background-color:var(--kc-plate-base,var(--kc-bg-void));background-image:var(--kc-plate-cones);background-repeat:no-repeat;background-size:100% 100%}
.kc-darkroom-plate::after{content:"";position:absolute;inset:0;pointer-events:none;background-image:repeating-linear-gradient(0deg,var(--kc-etch-line) 0 1px,transparent 1px 48px),repeating-linear-gradient(90deg,var(--kc-etch-line) 0 1px,transparent 1px 48px)}
.kc-bay-playhead{position:fixed;top:0;left:0;right:0;height:2px;z-index:45;pointer-events:none;background:linear-gradient(90deg,var(--kc-cyan),var(--kc-amber));opacity:.88}
.kc-ambient-bleed{position:absolute;inset:-10%;width:120%;height:120%;object-fit:cover;filter:blur(84px) saturate(185%) brightness(1.22);opacity:var(--kc-bleed-opacity,0.56);pointer-events:none;transition:opacity 260ms var(--kc-ease-out);-webkit-mask-image:linear-gradient(180deg,black 0%,black 48%,transparent 68%);mask-image:linear-gradient(180deg,black 0%,black 48%,transparent 68%)}
[data-kc-theme="safelight-fixer"][data-kc-mode="dark"] .kc-ambient-bleed{filter:blur(88px) grayscale(100%) sepia(100%) hue-rotate(308deg) saturate(340%) brightness(.62);opacity:.44}
[data-kc-theme="ecn2-bath"][data-kc-mode="dark"] .kc-ambient-bleed{filter:blur(88px) hue-rotate(12deg) saturate(145%) brightness(.68);opacity:.34}
[data-kc-theme="silver-halide"][data-kc-mode="dark"] .kc-ambient-bleed{filter:blur(88px) saturate(48%) brightness(.88);opacity:.38}
[data-kc-mode="light"] .kc-ambient-bleed{mix-blend-mode:screen;opacity:.24;filter:blur(92px) saturate(155%) brightness(1.12)}
.kc-gate-spill{position:absolute;inset:0;width:100%;height:100%;z-index:0;pointer-events:none;transform:scaleY(-1);filter:blur(16px) saturate(175%) brightness(.80);opacity:.34;-webkit-mask-image:linear-gradient(180deg,black 0%,rgb(0 0 0/.20) 34%,transparent 64%);mask-image:linear-gradient(180deg,black 0%,rgb(0 0 0/.20) 34%,transparent 64%)}
[data-kc-theme="safelight-fixer"][data-kc-mode="dark"] .kc-gate-spill{filter:blur(16px) grayscale(100%) sepia(100%) hue-rotate(308deg) saturate(310%) brightness(.68);opacity:.42}
[data-kc-theme="ecn2-bath"][data-kc-mode="dark"] .kc-gate-spill{filter:blur(16px) hue-rotate(12deg) saturate(140%) brightness(.76);opacity:.26}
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
[data-kc-mode="light"] .kc-film-d4,[data-kc-mode="light"] [data-kc-depth="4"]{background:radial-gradient(ellipse 95% 75% at 24% 10%,rgb(247 251 253/.62),rgb(236 244 248/.42)),linear-gradient(142deg,rgb(247 251 253/.86),rgb(236 244 248/.82));backdrop-filter:blur(14px) saturate(165%) brightness(1.24);-webkit-backdrop-filter:blur(14px) saturate(165%) brightness(1.24);box-shadow:inset 0 1px 0 var(--kc-meniscus-top),0 16px 38px rgb(12 24 34/.14)}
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
.kc-tick-rail{display:none;height:0;overflow:hidden;background-image:none;border-image:none;opacity:0;pointer-events:none}
.kc-corner-reticles{position:relative}.kc-corner-reticles::before{content:none;display:none;background-image:none;border-image:none}
.kc-weave{background-image:var(--kc-weave);background-repeat:repeat}
.kc-range{-webkit-appearance:none;appearance:none;width:100%;height:4px;border-radius:2px;background:rgb(4 5 8/.92);box-shadow:0 0 0 1px rgb(244 245 248/.82);cursor:pointer}[data-kc-mode="light"] .kc-range{background:rgb(42 32 19/.78);box-shadow:0 0 0 1px rgb(255 253 248/.88)}.kc-range::-webkit-slider-thumb{-webkit-appearance:none;appearance:none;width:22px;height:22px;border:none;background:var(--kc-range-thumb-svg) center/contain no-repeat;cursor:grab;transition:transform 160ms var(--kc-ease-spring)}.kc-range::-webkit-slider-thumb:active{transform:scale(1.1);cursor:grabbing}.kc-range::-moz-range-thumb{width:22px;height:22px;border:none;background:var(--kc-range-thumb-svg) center/contain no-repeat;cursor:grab}
.kc-inspector-wrap{position:relative;display:inline-block}.kc-inspector-trigger{display:inline-flex;align-items:center;gap:.45rem;min-height:44px;padding:.34rem .76rem;border-radius:var(--kc-radius-sm);border:1px solid var(--kc-line-strong);color:var(--kc-text);font:500 .8rem var(--kc-font-body);cursor:pointer;box-shadow:inset 0 1px 0 var(--kc-meniscus-top);transition:transform 180ms var(--kc-ease-out),opacity 180ms var(--kc-ease-out)}.kc-inspector-trigger:hover{transform:translateY(-1px)}
.kc-swatches{display:inline-flex;gap:3px;align-items:center}.kc-swatch{width:9px;height:9px;border-radius:2px;box-shadow:inset 0 0 0 1px rgb(255 255 255/.28)}[data-kc-mode="light"] .kc-swatch{box-shadow:inset 0 0 0 1px rgb(20 18 14/.28)}
.kc-inspector-popover{position:absolute;top:calc(100% + 32px);right:0;z-index:60;width:min(352px,calc(100vw - 24px));transform-origin:top right;transition:opacity 220ms var(--kc-ease-out),transform 220ms var(--kc-ease-spring)}.kc-inspector-popover[hidden]{display:none}
.kc-inspector-inner{padding:.9rem;display:flex;flex-direction:column;gap:.7rem}.kc-inspector-head{display:flex;align-items:center;justify-content:space-between;gap:.5rem}.kc-inspector-title{font:600 .95rem var(--kc-font-display);letter-spacing:-.01em;margin:0}.kc-inspector-hint{font:400 .7rem/1 var(--kc-font-body);color:var(--kc-muted)}.kc-inspector-cards{display:flex;flex-direction:column;gap:.45rem}
.kc-system-card{display:grid;grid-template-columns:auto 1fr auto;align-items:center;gap:.55rem;width:100%;min-height:44px;text-align:left;padding:.5rem .6rem;border:1px solid var(--kc-line);border-radius:var(--kc-radius-sm);color:var(--kc-text);background:rgb(var(--kc-depth-tint-rgb-2)/.24);cursor:pointer;transition:transform 180ms var(--kc-ease-out),opacity 180ms var(--kc-ease-out)}.kc-system-card[aria-pressed="true"]{background:rgb(var(--kc-accent-rgb)/.14);border-color:var(--kc-accent);box-shadow:inset 0 1px 0 var(--kc-meniscus-top)}[data-kc-mode="light"] .kc-system-card[aria-pressed="true"],[data-kc-mode="light"] .kc-seg-btn[aria-pressed="true"]{background:rgb(var(--kc-accent-rgb)/.14)}
.kc-system-meta{display:flex;flex-direction:column;gap:2px;min-width:0}.kc-system-name{font:600 .82rem var(--kc-font-body)}.kc-system-formula{font:400 .69rem/1.2 var(--kc-font-body);color:var(--kc-muted);white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.kc-seg-row{display:grid;grid-template-columns:repeat(3,1fr);gap:4px}.kc-seg-btn{min-height:44px;padding:.34rem .45rem;border:1px solid var(--kc-line);border-radius:var(--kc-radius-sm);background:rgb(var(--kc-glass-btn-rgb)/.08);color:var(--kc-text);font:500 .76rem var(--kc-font-body);cursor:pointer}[data-kc-mode="light"] .kc-seg-btn{background:rgb(15 23 42/.05)}.kc-seg-btn[aria-pressed="true"]{background:rgb(var(--kc-accent-rgb)/.18);color:var(--kc-text);border-color:var(--kc-accent);box-shadow:inset 0 1px 0 var(--kc-meniscus-top)}.kc-solid-toggle{width:100%;display:flex;align-items:center;justify-content:space-between;padding:.34rem .7rem}.kc-solid-state{font:500 .72rem var(--kc-font-body);opacity:.9}
.kc-slider-row{display:flex;flex-direction:column;gap:4px}.kc-slider-head{display:flex;justify-content:space-between;font:500 .74rem var(--kc-font-body);color:var(--kc-muted)}
[data-kc-solid="true"] .kc-darkroom-plate{background-image:none!important;background-color:var(--kc-bg-void)!important}
[data-kc-solid="true"] .kc-darkroom-plate::after,[data-kc-solid="true"] .kc-bay-playhead,[data-kc-solid="true"] .kc-ambient-bleed,[data-kc-solid="true"] .kc-gate-spill,[data-kc-solid="true"] .kc-film-grain,[data-kc-solid="true"] .kc-sheen,[data-kc-solid="true"] .kc-emission,[data-kc-solid="true"] .kc-film-surface>.kc-film,.kc-solid>.kc-film,.kc-solid>.kc-sheen,.kc-solid>.kc-emission{opacity:0!important;display:none!important}
[data-kc-solid="true"] .kc-film-surface,[data-kc-solid="true"] .kc-film,[data-kc-solid="true"] .kc-film-d0,[data-kc-solid="true"] .kc-film-d1,[data-kc-solid="true"] .kc-film-d2,[data-kc-solid="true"] .kc-film-d3,[data-kc-solid="true"] .kc-film-d4,[data-kc-solid="true"] [data-kc-depth],[data-kc-solid="true"] .kc-bezel,.kc-solid{background:var(--kc-surface-1)!important;backdrop-filter:none!important;-webkit-backdrop-filter:none!important;box-shadow:0 0 0 1px var(--kc-line-strong)!important}
[data-kc-solid="true"] .kc-btn-glass,[data-kc-solid="true"] .kc-seg-btn[aria-pressed="true"]{background:var(--kc-surface-2)!important;backdrop-filter:none!important;-webkit-backdrop-filter:none!important}
[data-kc-solid="true"] .kc-btn-primary{background:var(--kc-action)!important;color:var(--kc-action-ink)!important;backdrop-filter:none!important;-webkit-backdrop-filter:none!important}
[data-kc-solid="true"] .kc-weave{background-image:none!important}
@media (prefers-reduced-transparency:reduce){.kc-darkroom-plate{background-image:none!important}.kc-darkroom-plate::after,.kc-bay-playhead,.kc-ambient-bleed,.kc-gate-spill,.kc-film-grain,.kc-sheen,.kc-emission,.kc-film-surface>.kc-film{display:none!important}.kc-film-surface,.kc-film,.kc-film-d0,.kc-film-d1,.kc-film-d2,.kc-film-d3,.kc-film-d4,[data-kc-depth],.kc-bezel,.kc-btn-glass,.kc-btn-primary,.kc-seg-btn,.kc-system-card{background:Canvas!important;color:CanvasText!important;backdrop-filter:none!important;-webkit-backdrop-filter:none!important;box-shadow:0 0 0 1px CanvasText!important}}
@media (prefers-reduced-motion:reduce){*,*::before,*::after{animation:none!important;transition:none!important}}[data-reduced-motion="true"] *,[data-reduced-motion="true"] *::before,[data-reduced-motion="true"] *::after{animation:none!important;transition:none!important}
input[type="checkbox"]{-webkit-appearance:none;appearance:none;width:14px;height:14px;flex:0 0 14px;margin:0;border-radius:4px;border:1px solid var(--kc-line-strong);background-color:rgb(var(--kc-depth-tint-rgb-2)/.32);display:inline-grid;place-content:center;cursor:pointer;vertical-align:middle}
input[type="checkbox"]:checked{background-color:var(--kc-accent);border-color:var(--kc-accent);background-image:url("data:image/svg+xml,%3Csvg xmlns='http:%2F%2Fwww.w3.org%2F2000%2Fsvg' viewBox='0 0 12 12' fill='none'%3E%3Cpath d='M2.5 6.2L5 8.7 9.5 3.5' stroke='%230b0d10' stroke-width='1.8' stroke-linecap='round' stroke-linejoin='round'/%3E%3C/svg%3E");background-repeat:no-repeat;background-position:center;background-size:10px 10px}
[data-kc-mode="light"] input[type="checkbox"]:checked{background-image:url("data:image/svg+xml,%3Csvg xmlns='http:%2F%2Fwww.w3.org%2F2000%2Fsvg' viewBox='0 0 12 12' fill='none'%3E%3Cpath d='M2.5 6.2L5 8.7 9.5 3.5' stroke='%23faf8f4' stroke-width='1.8' stroke-linecap='round' stroke-linejoin='round'/%3E%3C/svg%3E")}
@media (forced-colors:active){.kc-darkroom-plate{background-image:none!important}.kc-darkroom-plate::after,.kc-bay-playhead,.kc-ambient-bleed,.kc-gate-spill,.kc-film-grain,.kc-sheen,.kc-emission,.kc-film-surface>.kc-film{display:none!important}.kc-film-surface,.kc-film,.kc-film-d0,.kc-film-d1,.kc-film-d2,.kc-film-d3,.kc-film-d4,[data-kc-depth],.kc-bezel,.kc-btn-glass,.kc-btn-primary,.kc-seg-btn,.kc-system-card{background:Canvas!important;color:CanvasText!important;backdrop-filter:none!important;-webkit-backdrop-filter:none!important;border:1px solid CanvasText!important;box-shadow:none!important}button,select,input,textarea{background:ButtonFace!important;color:ButtonText!important;border:1px solid ButtonText!important;box-shadow:none!important}input[type="checkbox"]{-webkit-appearance:auto!important;appearance:auto!important;background-image:none!important}.kc-weave{background-image:none!important}}
""".strip()

BATH_INSPECTOR_JS = """(function initFilmTheme(){
const VALID={'silver-halide':'light','ecn2-bath':'dark','safelight-fixer':'dark'},LABELS={'silver-halide':'01 Calcite','ecn2-bath':'02 Edit Bay','safelight-fixer':'03 Safelight'};
const ALIAS={'01':'silver-halide','halide':'silver-halide','calcite':'silver-halide','spar':'silver-halide','02':'ecn2-bath','ecn2':'ecn2-bath','edit-bay':'ecn2-bath','basalt':'ecn2-bath','bay':'ecn2-bath','03':'safelight-fixer','safelight':'safelight-fixer','finishing':'safelight-fixer'};
const SWATCH={'silver-halide':{light:['#0d5864','#5fb8c4','#f2f6f7'],dark:['#bfeef5','#4fd6e4','#06090d']},'ecn2-bath':{light:['#0b5966','#b08218','#c42858'],dark:['#4fd6e4','#e9c960','#e85682']},'safelight-fixer':{light:['#8f1537','#b08218','#f5f1f3'],dark:['#ff6188','#e9c960','#080407']}};
const CREST={'silver-halide':__CREST_HALIDE__,'ecn2-bath':__CREST_ECN2__,'safelight-fixer':__CREST_SAFELIGHT__};
const normTheme=(v)=>{if(!v)return null;const k=String(v).trim().toLowerCase();return VALID[k]?k:(ALIAS[k]||null);};
const clamp=(v,lo,hi,fb)=>{if(v===null||v===undefined||v==='')return fb;const n=Number(v);return Number.isFinite(n)?Math.min(hi,Math.max(lo,n)):fb;};
const normMode=(v)=>(v==='light'||v==='dark'||v==='auto')?v:null;
const root=(typeof document!=='undefined'&&document.documentElement)?document.documentElement:null;if(!root||!root.dataset)return;
const store=(typeof localStorage!=='undefined')?localStorage:null,q=(typeof params!=='undefined'&&params&&params.get)?params:new URLSearchParams(typeof location!=='undefined'?location.search:'');
const readS=(k)=>{if(!store)return null;try{return store.getItem(k);}catch(_){return null;}},writeS=(k,v)=>{if(!store)return;try{store.setItem(k,v);}catch(_){}};
let sys=normTheme(q.get('theme'))||normTheme(readS('kinocut.theme.system'))||normTheme(root.dataset.kcTheme)||'ecn2-bath';
let pref=normMode(q.get('mode'))||normMode(readS('kinocut.theme.pref'))||normMode(readS('kinocut.theme.mode'))||normMode(root.dataset.kcMode)||'auto',solid=q.get('solid')||readS('kinocut.theme.solid');
let pres=clamp(q.get('presence')||readS('kinocut.theme.presence'),0.35,1.0,0.68),hala=clamp(q.get('halation')||readS('kinocut.theme.halation'),0.0,1.0,0.55);
const isSolid=solid==='true'||solid==='on'||solid==='1'||(solid==null&&root.dataset.kcSolid==='true');
const resolvePol=(t,p)=>{if(p==='light'||p==='dark')return p;if(typeof window!=='undefined'&&typeof window.matchMedia==='function'){try{return window.matchMedia('(prefers-color-scheme: dark)').matches?'dark':'light';}catch(_){}}return VALID[t]||'dark';};
const CODES={'silver-halide':'01','ecn2-bath':'02','safelight-fixer':'03'};
const ORDER=['silver-halide','ecn2-bath','safelight-fixer'];
const EDGES={'silver-halide':'BAY 01 · AG · CALCITE ◆ 24FPS','ecn2-bath':'BAY 02 · KYANITE BASALT ◆ 24FPS','safelight-fixer':'BAY 03 · 650NM · GATE ◆ 24FPS'};
const syncCrests=(t)=>{const svg=CREST[t];if(!svg)return;const tc=document.getElementById('kcTriggerCrest');if(tc)tc.innerHTML=svg;if(typeof document.querySelectorAll!=='function')return;Array.from(document.querySelectorAll('.crest-well svg')).forEach((el)=>{if(el.parentNode&&el.parentNode.innerHTML!==undefined){el.parentNode.innerHTML=svg;}else if(el.outerHTML!==undefined){el.outerHTML=svg;}});Array.from(document.querySelectorAll('[data-kc-crest]')).forEach((el)=>{if(el.tagName&&String(el.tagName).toLowerCase()==='svg'){if(el.outerHTML!==undefined)el.outerHTML=svg;}else{el.innerHTML=svg;}});Array.from(document.querySelectorAll('[data-kc-index]')).forEach((el)=>{el.textContent=CODES[t]||'02';});Array.from(document.querySelectorAll('[data-kc-edge-code]')).forEach((el)=>{el.textContent=EDGES[t]||EDGES['ecn2-bath'];});};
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
if(typeof document.addEventListener==='function'){document.addEventListener('click',(e)=>{if(pop&&!pop.hidden&&!pop.contains(e.target)&&(!trig||!trig.contains(e.target)))setOpen(false);});document.addEventListener('keydown',(e)=>{const tag=e.target&&e.target.tagName?e.target.tagName.toLowerCase():'';if(e.key==='Escape'&&pop&&!pop.hidden){setOpen(false);if(trig&&trig.focus)trig.focus();}else if((e.key==='b'||e.key==='B')&&!e.metaKey&&!e.ctrlKey&&!e.altKey&&tag!=='input'&&tag!=='textarea'&&tag!=='select'){if(e.shiftKey){if(pop&&trig)setOpen(true);}else{const i=ORDER.indexOf(sys);apply(ORDER[(i+1)%ORDER.length],pref,root.dataset.kcSolid==='true',pres,hala);}}});}
if(typeof window!=='undefined'&&typeof window.matchMedia==='function'){try{const mq=window.matchMedia('(prefers-color-scheme: dark)');if(mq&&mq.addEventListener)mq.addEventListener('change',()=>{if(pref==='auto')apply(sys,'auto',root.dataset.kcSolid==='true',pres,hala);});}catch(_){}}
const liveSrc=__LIVE_THEME_SRC__;if(liveSrc&&typeof location!=='undefined'&&String(location.protocol)==='file:'&&typeof document==='object'&&document.createElement){let lastLive='';const dropLive=(s)=>{if(s.parentNode)s.parentNode.removeChild(s);};const pullLive=()=>{if(document.hidden)return;const s=document.createElement('script');s.src=liveSrc+'?t='+Date.now();s.onload=()=>dropLive(s);s.onerror=()=>dropLive(s);(document.body||document.documentElement).appendChild(s);};window.__kinocutLiveTheme=(p)=>{if(!p||typeof p!=='object')return;const t=normTheme(p.system);if(!t)return;const key=String(p.v)+'|'+String(p.system)+'|'+String(p.polarity)+'|'+String(p.changed);if(key===lastLive)return;lastLive=key;apply(t,p.polarity==='light'?'light':'dark',root.dataset.kcSolid==='true',pres,hala);};pullLive();setInterval(pullLive,1500);}
})();"""
