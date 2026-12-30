# Kinocut now

**Published:** 2.6.1 · **210 MCP / 180 CLI** · 2026-12-29 · `docs/public_claims.json`; the default MCP registration is a curated 18-tool core (`KINOCUT_TOOLS=all` serves 210). PyPI/npm, GitHub release `v2.6.1`, GHCR, Homebrew (`kyanitelabs/tap/kinocut`), `kinocut.dev`, the Chrome Companion GitHub Pages ZIP, and the official MCP Registry (`tech.kyanitelabs/kinocut` local stdio package) report 2.6.1; shim `mcp-video==1.6.32` pins it. Closes MCP 2.x runtime, discovery, and live-verification gaps (#1058, #1060) — family-dispatched `video_direct_apply`/`output_exists` elicitation, cooperative `tasks/cancel` subprocess shutdown, session-scoped `_TaskStore`, standalone background task elicitation/progress, single `starting`/`complete` family envelope, GitHub Pages `.well-known/*`, and fail-closed live Pages + Homebrew checks — and adds five zero-quality-loss internal optimizations (#1061). External Hermes PR [#179504](https://github.com/NousResearch/hermes-agent/pull/179504) (tracking `#726`), Grok PR [#1591](https://github.com/xai-org/plugin-marketplace/pull/1591), fleet rollout, and final owner acceptance remain separate.

**Historical 2.6.0:** 2026-12-29 · shim 1.6.31 · native MCP 2.x form elicitation, stage-named progress notifications, async task lifecycle (`tasks/get`, `tasks/list`, `tasks/result`, `tasks/cancel`), `cache_hints`, and `serverInfo` `websiteUrl`/PNG/SVG `icons` (#1050, #1051), plus post-2.5.2 hardening and CI reliability (#1042, #1046, #1048).

**Historical 2.5.2:** 2026-12-29 · shim 1.6.30 · post-2.5.1 clock/Display-Matrix/coarse-time-base `frame_cut`, zero-extra optional dependency guards, `mcp_video.te.init_project` shadowing, body-swap/snapshot handle safety, `py.typed`, built-artifact pin checks, and CI lockfile gates.

**Historical 2.5.1:** 2026-12-29 · shim 1.6.29 · one-command Omarchy integration, `mcp>=2.3,<3`, frame-cut/merge/body-swap/ownership fixes.

**Development candidate:** 2.6.1 · **210 MCP / 180 CLI** (tip equals published `2.6.1`, shim `1.6.32`).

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
