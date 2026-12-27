# Third-party notices

Kinocut is Apache-2.0 (see [LICENSE](LICENSE)). It bundles four SIL Open Font License 1.1
typefaces and calls or depends on the software below. Python package licences were read from
each package's installed metadata on 2026-11-11; bundled font notices were updated for 2.5.0
on 2026-12-26. The package's or font's own licence file is authoritative.

## Bundled

| Item & Author | Role in Kinocut | Licence | Where |
| --- | --- | --- | --- |
| Chakra Petch (The Chakra Petch Project Authors) | HarfBuzz-outlined `KINO`+`CUT` brand wordmark | SIL Open Font License 1.1 | [assets/CHAKRA-PETCH-OFL.txt](assets/CHAKRA-PETCH-OFL.txt) |
| Space Grotesk (`SpaceGrotesk-700.woff2`, Copyright (c) 2018–2020 Florian Karsten) | Offline Cinema-Glass display headings (Python UI & Chrome MV3 Companion) | SIL Open Font License 1.1 | [kinocut/fonts/OFL-NOTICES.txt](kinocut/fonts/OFL-NOTICES.txt), [extensions/chrome/fonts/OFL-NOTICES.txt](extensions/chrome/fonts/OFL-NOTICES.txt) |
| Plus Jakarta Sans (`PlusJakartaSans-400.woff2`, `PlusJakartaSans-700.woff2`, Copyright (c) 2020 Tokotype) | Offline Cinema-Glass body and control UI copy (Python UI & Chrome MV3 Companion) | SIL Open Font License 1.1 | [kinocut/fonts/OFL-NOTICES.txt](kinocut/fonts/OFL-NOTICES.txt), [extensions/chrome/fonts/OFL-NOTICES.txt](extensions/chrome/fonts/OFL-NOTICES.txt) |
| JetBrains Mono (`JetBrainsMono-400.woff2`, `JetBrainsMono-600.woff2`, Copyright (c) 2020 JetBrains s.r.o.) | Offline tabular SMPTE timecodes, KeyKode rails, LUFS meters, and SHA-256 receipts (Python UI & Chrome MV3 Companion) | SIL Open Font License 1.1 | [kinocut/fonts/OFL-NOTICES.txt](kinocut/fonts/OFL-NOTICES.txt), [extensions/chrome/fonts/OFL-NOTICES.txt](extensions/chrome/fonts/OFL-NOTICES.txt) |

## FFmpeg (not bundled)

Kinocut runs the FFmpeg on your `PATH`; it does not ship FFmpeg. FFmpeg is LGPL 2.1+ by
default and GPL 2+ when built with GPL components such as libx264, which Kinocut's core
render paths select. Which licence applies depends on the build you install, and a GPL
build changes redistribution obligations if you repackage it. See
[docs/MCPB_SUPPLY_CHAIN.md](docs/MCPB_SUPPLY_CHAIN.md).

## Python dependencies

Core (installed with `kinocut`):

| Package | Licence |
| --- | --- |
| mcp | MIT |
| anyio | MIT |
| click | BSD-3-Clause |
| cryptography | Apache-2.0 OR BSD-3-Clause |
| PyJWT | MIT |
| pydantic | MIT |
| python-multipart | Apache-2.0 |
| starlette | BSD-3-Clause |
| rich | MIT |

Optional extras (only when you install them):

| Package | Extra | Licence |
| --- | --- | --- |
| pillow | image, client | MIT-CMU |
| numpy | image, audio | BSD-3-Clause AND 0BSD AND MIT AND Zlib AND CC0-1.0 |
| scikit-learn | image | BSD-3-Clause |
| webcolors | image | BSD |
| scipy | audio-enhanced | BSD |
| soundfile | audio-enhanced | see the package; not checked here |
| anthropic | image-ai | see the package; not checked here |
| httpx | image-ai | BSD-3-Clause |

Transitive dependencies carry their own licences. Regenerate this list from
`pyproject.toml` with `pip-licenses` or `uv pip list` plus each package's metadata
when dependencies change.
