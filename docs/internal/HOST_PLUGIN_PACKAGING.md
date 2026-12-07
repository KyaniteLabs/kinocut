# Host plugin packaging (E8)

The Git checkout/source archive remains the catalog source. The Kinocut Python
source distribution (`kinocut-*.tar.gz`) is the downloadable package carrying
the same host payload. Extract it and preserve the paths below; pip installs the
runtime, not host plugins. The Python wheel and thin npm launcher are not host
plugin archives. The Claude Desktop `.mcpb` is a separate artifact.

## Inventory on canonical master

Measured at `c890db7f5f39430acfcf14ae8cf1f9e51da56351`: `git archive`
contained all 21 paths below (and the development-only Desktop JS test). The
build for that same checkout contained **0 of 21** in the Python sdist and none
in the runtime wheel or npm tarball. The staged `.mcpb` built separately and
already carried its own manifest, stdio launcher, icon, and README.

| Existing surface | Paths relative to the extracted sdist root |
| --- | --- |
| Hermes Agent / Agent Plugins v1 layout | `plugins/kinocut/plugin.json`, `plugins/kinocut/mcp.json`, shared skills |
| Hermes Desktop | The Hermes layout plus `plugins/kinocut/desktop/plugin.js` |
| Claude Code / Cowork and documented Claude-layout consumers (OpenClaw / ClawHub, Grok Build, ZCode) | `plugins/kinocut/.claude-plugin/plugin.json`, `plugins/kinocut/.mcp.json`, shared skills and icon; ZCode's catalog route is separate |
| Cursor | `.cursor-plugin/marketplace.json` points to `plugins/kinocut`, which contains `.cursor-plugin/plugin.json`, `mcp.json`, icon and skills |
| MiniMax | `plugins/kinocut/.minimax-plugin/plugin.json`, `plugins/kinocut/kinocut.mcp.json`, icon and skills |
| Kimi Code | `plugins/kinocut/kimi.plugin.json` and shared skills |
| OpenCode | `plugins/kinocut/opencode-plugin/{opencode.json,index.js,README.md}` and the sibling skills directory |
| Gemini CLI | `gemini-extension.json` at the extracted root |
| Shared plugin assets | `plugins/kinocut/{README.md,LICENSE,NOTICE,icon.png,assets/icon.png}` and `plugins/kinocut/skills/{kinocut,kinocut-repurpose}/SKILL.md` |
| Claude Desktop MCPB | Separate `.mcpb` built by `scripts/build-mcpb.py`; the sdist already carries the staging inputs |

Direct MCP configuration examples are not plugins. This change does not cover
Chrome or T3, change pins, or validate or promote a live host catalog.

## Deliberate boundaries and gates

- **Host acceptance gate:** archive inspection proves payload presence and byte
  integrity, not host installation or catalog approval. Any marketplace
  submission, repin, or approval claim requires a clean install on the intended
  host and that catalog's review. Keep the Claude dependency audit snapshot in
  `packaging/claude-plugin/` in Git; it is directory review evidence, not a
  launcher input or an installed plugin dependency file.
- **Native MCPB promotion gate:** E8 only inspects the existing staged artifact.
  Promotion of a self-contained native MCPB requires the production receipts
  and platform checks in [the MCPB guide](../MCPB.md).
- **New host surface gate:** add no layout for a direct-MCP-only client without a
  documented host manifest, a supported install path, and a clean-host smoke
  test. Do not add plugin payloads to runtime wheels or npm launchers unless a
  supported install path actually needs them.

Run `python -m build --outdir dist`, then
`python .github/scripts/check-built-artifacts.py dist` and
`python -m pytest -q tests/test_kinocut_distribution.py`. The distribution test
checks the exact host paths and compares each archived file to its source bytes.
