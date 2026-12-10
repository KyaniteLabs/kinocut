# Host plugin packaging (E8)

The Git checkout/source archive remains the catalog source. The Kinocut Python
source distribution (`kinocut-*.tar.gz`) is the downloadable package carrying
the same host payload. Extract it and preserve the paths below; pip installs the
runtime, not host plugins. The Python wheel and thin npm launcher are not host
plugin archives. The Claude Desktop `.mcpb` is a separate artifact.

## Inventory on canonical master

The gap this work closed, measured at `c890db7f5f39430acfcf14ae8cf1f9e51da56351`:
`git archive` contained all 21 paths below (and the development-only Desktop JS
test), while the build for that same checkout contained **0 of 21** in the
Python sdist and none in the runtime wheel or npm tarball.

Re-measured at `be71423bc0375338b6a12ba6db8eaf00db9f0eda` (2026-12-09, clean
checkout, `python -m build` 1.6.1), after the sdist allowlist change and after
E7 landed:

- The sdist carries 755 files. **25** are under the host-plugin paths: the 21
  contract files below, plus the four E7 `plugins/kinocut/t3-code/` files.
- Those four ship only because they live inside the bundle directory. The
  distribution test byte-checks them but does not count them as a supported
  surface here; T3 Code acceptance is E7's gate.
- The wheel carries no host-plugin file. The npm tarball holds `LICENSE`,
  `bin/kinocut.js` and `package.json`. The `.mcpb` carries its own manifest,
  stdio launcher, icon, and README.
- `plugins/kinocut/desktop/plugin.test.mjs` is development-only and excluded
  from every distribution artifact.
- The Chrome extension (`extensions/chrome/`, E6) is in none of these artifacts.
- Three other non-Chrome, non-T3 surfaces exist on master outside the
  host-plugin paths. None is a host-plugin payload, none is in an artifact, and
  this change adds none of them:
  - Repository skills: `skills/{kinocut,kinocut-repurpose,mcp-video}/SKILL.md`
    with Codex metadata in `agents/openai.yaml` (6 files). The install guide and
    `llms.txt` link them at their GitHub paths; the plugin bundle carries its
    own two skills. See the skill-distribution gate below.
  - Direct MCP configuration examples under `examples/`:
    `.github/scripts/check-built-artifacts.py` forbids `/examples/` in artifacts.
  - Directory listing metadata `glama.json` and `smithery.yaml`: repository-root
    listing metadata for the Glama and Smithery directories, not install
    payloads; `smithery.yaml` stays under the E5 version-drift pin.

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
  supported install path actually needs them. The distribution test fails on any
  file it finds under the host-plugin paths that is neither one of the 21 above
  nor inside E7's `t3-code/` subtree, so a new surface has to be registered here
  deliberately.
- **Skill-distribution gate:** the repository skills under `skills/` stay in
  the checkout and the source archive. The install guide and `llms.txt` link
  their GitHub paths, and no documented install path reads them from the sdist.
  Packaging them needs such a path, a contract entry here, and a keep-or-drop
  decision on the legacy `mcp-video` skill.
- **Contract gate:** the distribution test needs a build frontend. `.[dev]`
  ships `build` for that reason, and every CI job that collects `tests/`
  installs `.[dev]`; `test` and `compatibility` are the jobs that run this file.
  Without a frontend the test skips on a developer machine and fails when `CI`
  is set; it is never allowed to skip in CI. Before that rule the CI virtual
  environment had no frontend and the runner image has no `uv`, so CI skipped
  the test. That is how #891's four `t3-code/` files left master's contract red
  off CI without a red build.

Run `python -m build --outdir dist`, then
`python .github/scripts/check-built-artifacts.py dist` and
`python -m pytest -q tests/test_kinocut_distribution.py`. The distribution test
requires the 21 host paths, rejects any unlisted file under the host-plugin
paths, and compares each archived file to its source bytes.
