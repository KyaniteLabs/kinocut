# Kinocut now

**Published:** 2.5.1 · **210 MCP / 180 CLI** · 2026-12-29 · `docs/public_claims.json`; the default MCP registration is a curated 18-tool core (`KINOCUT_TOOLS=all` serves 210). PyPI/npm, GitHub release `v2.5.1` and the official MCP Registry (`tech.kyanitelabs/kinocut` local stdio package) report 2.5.1; shim 1.6.29 pins it. 2.0.1 fixes the review card on a plain install (no Pillow needed). Hermes catalog review, site deployment, fleet rollout and final owner acceptance remain separate.

**Development candidate:** 2.5.1 · **210 MCP / 180 CLI** (equals published 2.5.1; 2.5.2 backlog in #1036; adds one-command Omarchy integration: `kino theme omarchy --install` writes a theme hook, a launcher entry and the skill link and switches the theme to follow Omarchy; open review pages follow a theme switch live; `kino review-ui --open` opens the Edit Bay on a clip; a CLI command that runs 10 s or longer posts a desktop notice; `kino doctor` reports the Omarchy integration state; `video_export` returns a Video Receipt by default, with four stills and an `Audio` fact; the MCP server runs on mcp 2.x (`mcp>=2.3,<3`) with unchanged tool listings and result text; fixes made in the 2.5.1 release window, among them `frame_cut` keeping its last frame on FFmpeg 7.1, failed renders leaving nothing at the output path, `video_body_swap` accepting a standalone audio file, and every corrupt frame reported on FFmpeg 9; on top of 2.5.0)

Historical audit and backlog records: [September 30 report](../research/github-backlog/2026-09-30/REPORT.md) · [debt closure ledger](../research/DEBT_CLOSURE.md) ([PR #588](https://github.com/KyaniteLabs/kinocut/pull/588), [PR #596](https://github.com/KyaniteLabs/kinocut/pull/596), [PR #587](https://github.com/KyaniteLabs/kinocut/pull/587)). Paid accuracy, representative listening, human desktop review and external owner gates remain explicitly separate.

**Historical product checkpoint:** Phase 1–4 + Track E **GO**. Current sound
support covers deterministic processing and measured policy/resource controls;
full-episode and listening acceptance require separate evidence. See the
[supported-scope amendment](../research/debt-closure-operations.md).

**Historical release provider verification (2026-10-02):** PyPI/npm/GitHub latest release/canonical MCP Registry reported 1.16.0; shim 1.6.15 forwarded canonical extras and pinned 1.16.0. The live site was verified at 1.16.0 on 2026-10-05, superseding the older site-update and DNS blockers. Website 1.16.1 source is prepared; deployment, rendered acceptance and fleet rollout remain open. Forgejo product synchronization is disabled; canonical website source remains Forgejo.

**Default agent path:** doctor/info → `video_intent` (`goal=` compiles a cutfile; a 360/desk/table goal also proposes a `360_assembly_plan`) → review → render → QC → human review. Operator guide: [360_ASSEMBLY.md](../360_ASSEMBLY.md).

**Human residuals:** directories #88 and launch #90. GitHub Dependabot is canonical; the old Forgejo Renovate-token gate is superseded and those tokens must not be provisioned for Kinocut ([HUMAN_GATES](../HUMAN_GATES.md)). First-10 **closed**. MCPB unsigned is the selected `user-configured-local-access` path; its exact-digest hosted and desktop-install gates remain distinct. Real X4 dogfood is optional; synthetic 2:1 fixtures cover the compiler.

**Historical provider verification (2026-09-30):** PyPI and npm report **1.15.3**; live kinocut.dev JSON-LD and llms.txt also report **1.15.3**. GitHub `releases/latest` reports **1.15.0**. The MCP Registry request returned **403**, so its current version is unverified. These checks do not prove every provider is aligned or every site page is visually correct.

**Historical site verification (2026-10-01, 22:58 UTC):** certificate-verified homepage
and llms requests returned 200 for the disclosed verification client and confirmed
the published 1.15.3 stamp. [Response digests and client limits](../proofs/2026-10-01-published-site-verification.md)
supersede the earlier blocked observations for issue #479. Candidate 1.16.0,
other pages/providers, visual acceptance and the Phase-0 exit are not accepted
by this check.

**Desk residual:** Colima is the operator M4 Mac, not Mini. Do not restart `forgejo-runner` mid-job (exact 80s fail). Perf-committee reports are inspect receipts only ([README](perf-committee/README.md)). Receipt: 2026-08-19 ops closeout (removed 2026-10-11; see git history).

**Perf receipt:** cheap CLI + import timings in [golden-path-timings.md](golden-path-timings.md) — baseline only, not an optimized claim.

**Current development review:** [2026-09-30 ops disposition](2026-09-30-ops-disposition.md) records which old operational gates are superseded and which still require owner evidence. Local runtime adaptations are Unreleased; published identity remains above.

**Living authority:** ops closeout 2026-08-19 (removed; see git history) · [residual matrix](2026-08-12-residual-maturity-matrix.md) · [HUMAN_GATES](../HUMAN_GATES.md). S+ excellence PRD is local-only (`.omx/plans/`, gitignored).
