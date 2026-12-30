# Kinocut agent guide

GitHub (`KyaniteLabs/kinocut`) is the canonical repository for code, issues, PRs, releases, and CI. Branch from `github/master` (or the GitHub default remote), never from a stale Forgejo mirror. Leave `fetch.pruneTags` disabled when talking to a diverged remote.

## Read when triggered

- Contributing, duplicate-issue check, PR checks, and commit conventions: `CONTRIBUTING.md`
- Review-only judgment calls (no lint duplicates): `CODING_STANDARDS.md`
- Release preparation, post-publish cutover, sites, and registry checks: `docs/RELEASE_RITUAL.md`
- Public claims and single-source version facts: `docs/public_claims.json`
- MCP tool surface baseline and regeneration: `docs/MCP_TOOL_SURFACE_BASELINE.md`
- Canonical public agent workflow skill: `skills/kinocut/SKILL.md`
- Plugin and host manifests: `plugins/kinocut/README.md` and `docs/INSTALL_PLATFORMS.md`
- Chrome Companion extension and tests: `extensions/chrome/README.md`
- Omarchy desktop installer and theme hook: `packaging/omarchy/README.md`

## Core architecture deltas

- Public MCP surface uses a 18-tool curated default (`core`), 8 operation families plus `list_operations`/`describe_operation`, and `KINOCUT_TOOLS=all` (210 tools) or `profile:editor` (117 tools). Verify changes against `tests/fixtures/mcp_tool_surface_baseline.json`.
- CLI entry point `kino` exposes 180 commands independently of MCP registration.
- Compatibility shim `compat/mcp-video-shim` (`mcp-video`) is versioned separately from `kinocut` and pins the candidate `kinocut` version in `pyproject.toml`.
- Runtime requires `mcp>=2.3,<3`. Zero-extra core imports (`kinocut`, `kinocut_sound`) must work without optional extras (`numpy`, `PIL`, `yaml`).
- Error messages returned to users/agents must pass `tests/test_public_error_value_guard.py`.
- `mcpb.yml` enforces strict platform skip budgets (`21` Linux / `21` macOS / `87` Windows); branch per platform instead of skipping new tests unconditionally.

## Local verification rules

- Run tests and CLI checks with throwaway `HOME`, `KINOCUT_DATA_DIR`, and `KINOCUT_STATE_DIR` so test runs never pollute user state or `outputs.jsonl`.
- Keep free disk space above 5 GiB before generating media fixtures.
- Never launch Chrome (even headless) from local tests or checks.
- Stage explicit paths only; keep commit signing enabled; never run `git stash` in shared checkouts.
- Before pushing a code PR, run targeted tests plus `ruff check`, `pyright`, and `tests/test_public_error_value_guard.py`. Run `node --test extensions/chrome/extension.test.mjs` when touching extension files.
- Before claiming a release ready, build the real wheels/sdists and run `.github/scripts/check-built-artifacts.py` plus `scripts/check_version_drift.py` and `scripts/check_release_docs.py`.
- Use squash-only merges on GitHub and wait for real execution checks (not skipped or echo-green placeholders).

## Documentation rules

- When changing tool/CLI counts, version pins, or schema sizes, update `docs/public_claims.json` and run `scripts/sweep_install_pins.py` / `scripts/apply_public_release_cutover.py`.
- Preserve historical release-note files verbatim once published; update live status in `docs/status/NOW.md` and the current release notes on `master`.
- Do not copy policy, credentials, machine-specific paths, or private operational notes into tracked files.
