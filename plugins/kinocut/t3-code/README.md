# Kinocut for T3 Code

This directory is a local Claude Code plugin and a source of MCP settings for T3 Code.
Either route runs the published Kinocut package over stdio on the **T3 host**, not
on the machine displaying the T3 client. The host needs `uvx` on its PATH, Python
3.11 or newer, and FFmpeg for video work. The first launch needs access to PyPI
unless the package is already cached.

## Install locally (choose one route)

**T3 Code MCP settings (recommended):** Add a stdio server named `kinocut` in the
environment's MCP Servers settings. Copy `command` and the individual `args` from
[`.mcp.json`](.mcp.json). Enable the server for the project/thread if it has tool
overrides. The checkout's `.mcp.json` is not automatically imported into T3's
environment settings.

**Claude Code provider only:** Add `--plugin-dir` and the absolute path to this
directory as two launch arguments in the Claude Code provider settings. Use a new
provider session for changes to take effect. This route is provider-specific; do
not also add Kinocut in T3's MCP settings or load the other Kinocut Claude plugin
in that provider session.

Use the read-only `video_doctor` tool to confirm the connection and check host
readiness. It does not need a media file. Its optional capability checks may
report missing dependencies even when MCP is working.

## Edit-Bay cinema-glass GUI & theme parity

HTML review cards (`video_review_card`), projection-gate / blinded A/B review
pages (`write_review_surface` / `write_blinded_review_surface`, sharing
`kinocut-fonts.css`), and audio audition pages (`build_ab_audition`) honor the
active Edit-Bay cinema-glass theme (`silver-halide`, `ecn2-bath`,
`safelight-fixer`, or `omarchy` live follow). In `2.5.0+` (available from a
`2.5.0` checkout today or once `2.5.0` publishes), configure it on the T3 host
with `kino theme set <system>`. Hosts running `2.5.0+` also gain `186.76x`
aggregate streaming FFmpeg heap reduction, `45.20x` 9-kernel vectorized DSP
speedup, and optional `KINOCUT_COMPACT_SCHEMAS=1` (`-35.2%` full schema bytes);
see the [2.5.0 RC release notes](../../../docs/status/2026-12-26-2.5.0-release-notes.md).

## Status

- **Prepared:** Local plugin files and version-pinned MCP wiring in this checkout.
- **Isolated:** See [the smoke-test record](VERIFICATION.md) for the exact T3 build and what was exercised.
- **Production:** Not installed in the production T3 service or submitted to any marketplace by this change.
