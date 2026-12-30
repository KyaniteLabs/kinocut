# Release ritual

Minimum steps to cut, publish, and close out a public Kinocut release. Engineering publish automation lives in `.github/workflows/publish.yml`.

## 0. Authority

Land every change through a reviewed GitHub pull request with real exact-head CI checks green (not skipped or echo-green placeholders). Cut tags and GitHub Releases from canonical GitHub history (`github/master`). Never set `published_version` in `docs/public_claims.json` until `scripts/verify_published_claims_live.py` passes against the live registries.

## 1. Prepare the candidate

1. Run `python scripts/apply_public_release_cutover.py --phase prepare --version <new> --previous-version <old> --date <YYYY-MM-DD> --mcp-tools <N> --cli-commands <M> --apply`.
2. Update `compat/mcp-video-shim` version, `uv.lock`, `CHANGELOG.md`, and `docs/status/<YYYY-MM-DD>-<new>-release-notes.md`.
3. Build real artifacts (`kinocut` wheel + sdist and `compat/mcp-video-shim` wheel + sdist) and verify:
   - `python .github/scripts/check-built-artifacts.py <dist-dir>` reports clean (zero stale pins, `py.typed` present, no extraneous repo files in sdist).
   - `python scripts/check_version_drift.py --expect-version <new>` passes.
   - `python scripts/check_release_docs.py` passes (exact bullet parity, reachable commit SHAs, no stale RC status after publish).
   - `ruff`, `pyright`, `node --test extensions/chrome/extension.test.mjs`, and full test suite pass.

## 2. Tag, publish, and verify live registries

1. Merge the candidate PR to `master` (squash), wait for real CI verdict, then tag and publish via `.github/workflows/publish.yml` (PyPI `kinocut` and `mcp-video`, npm `kinocut@latest`, GitHub Release `v<new>`, GHCR, Homebrew tap reusing the built formula artifact, official MCP Registry `tech.kyanitelabs/kinocut` and `io.github.KyaniteLabs/mcp-video`, and Chrome Web Store upload via `scripts/publish_chrome_webstore.py`).
2. Run `python scripts/verify_published_claims_live.py --version <new> --check-pages --check-site` to verify PyPI, npm, GitHub Release, Homebrew, the official MCP Registry, GitHub Pages, and `kinocut.dev` all serve `<new>` (fail-closed).
3. Run `python scripts/check_catalog_pins.py --latest <new> --external-advisory` (or confirm `Catalog pins` passes post-publish; internal pins green, external third-party catalog lag tracked explicitly).

## 3. Post-publish cutover (do not skip)

Publication is the gate, not the finish line. Once PyPI serves `<new>`:

```bash
python scripts/apply_public_release_cutover.py --phase post-publish \
  --version <new> --previous-version <old> --date <YYYY-MM-DD> \
  --mcp-tools <N> --cli-commands <M> --mcp-video-version <shim> --apply
cd packaging/claude-plugin && uv lock
```

Then update in the same PR:

- `packaging/claude-plugin/pyproject.toml` (`version = "<new>"`)
- `packaging/omarchy/install-omarchy.sh` (`RUNTIME_PIN="kinocut==<new>"`)
- `packaging/aur/PKGBUILD` (`pkgver=<new>` and live PyPI sdist `sha256sums`)
- `extensions/chrome/extension.test.mjs` and `tests/test_kinocut_distribution.py` (`PLUGIN_RUNTIME_VERSION`)
- Release-notes status (`Published`) and `docs/status/NOW.md` / `ROADMAP.md` / `README.md` / `llms.txt` / `docs/MCP_TOOL_SURFACE_BASELINE.md` prose
- Run `pytest tests/test_public_claims.py tests/test_install_pin_sweep.py tests/test_public_surface.py tests/test_kinocut_distribution.py -q`

## 4. Three agent-facing bullets

Keep these three bullets identical across the GitHub Release body, `CHANGELOG.md`, release notes, and `kinocut.dev/changelog.html`:

1. **What agents can do now**
2. **What got safer** (guardrail, receipt, doctor)
3. **Compatibility note** (if any)

## 5. Refresh live web surfaces and directories

- **GitHub Pages:** `.github/workflows/pages.yml` deploys automatically on every push to `master` (publishing `llms.txt`, `server.json`, `.well-known/mcp.json`, `.well-known/api-catalog`, and `downloads/latest.json` plus the Chrome Companion ZIP), and `.github/workflows/claims-live.yml` verifies it automatically via `workflow_run`.
- **`kinocut.dev`:** in the canonical Forgejo `kinocut-site` repo, run `node scripts/release-cutover.mjs ../kinocut/docs/public_claims.json && node --test` to update `release.json` and generated pages, merge on Forgejo, mirror `master` to GitHub, deploy to Cloudflare Pages (`npx wrangler pages deploy . --project-name kinocut-dev --branch main`), and confirm `python scripts/verify_published_claims_live.py --version <new> --check-site`.
- **Directories:** review [DIRECTORY_STATUS.md](DIRECTORY_STATUS.md) and file follow-ups for lagging external listings.
