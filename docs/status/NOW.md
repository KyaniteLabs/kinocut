# Kinocut now

**Published:** 2.4.0 · **210 MCP / 179 CLI** · 2026-12-12 · `docs/public_claims.json`; the default MCP registration is a curated 18-tool core (`KINOCUT_TOOLS=all` serves 210). PyPI/npm, GitHub release `v2.4.0` and the official MCP Registry (local `uvx kinocut==2.4.0` stdio package) report 2.4.0; shim 1.6.27 pins it. 2.0.1 fixes the review card on a plain install (no Pillow needed). Hermes catalog review, site deployment, fleet rollout and final owner acceptance remain separate.

**Development candidate:** 2.5.0 · **210 MCP / 180 CLI** (adds the Edit-Bay Basalt × Resonant Thin-Membrane Cinema-Glass UI system across review, blinded A/B, audition, Review Card, Chrome Companion, and Hermes Desktop Studio plus `kino theme`, streaming `O(1)`-buffer FFmpeg rawvideo/PCM sinks, vectorized audio/mix/BPM DSP, content-addressed Revideo `node_modules` caching, durable reversible frame-indexed voice-editing sessions, Claude/Codex repo marketplaces, `kino doctor` update check, grouped `kino --help`, and 9:16 safe-zone guide alignment on top of 2.4.0; 18-tool default unchanged; published counts stay 210 / 179). Release is prepared and not yet published. Pip history in one line: 1.14.1 = 360 dual-cam + lazy import; 1.15.0 = honest diagnostics + first-class Windows; 1.15.1 (2026-08-31) = registry ownership (shim 1.6.12, #469) + object-matte streaming decode/scratch guards (#412/#414, installable as `kinocut[object-matte]==1.15.1`); 1.15.2 (2026-09-24) = guarded Revideo operations + verified stereo mastering + adversarial hardening, surface 201 MCP / 173 CLI.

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
