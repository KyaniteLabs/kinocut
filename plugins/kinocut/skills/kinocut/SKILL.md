---
name: kinocut
description: Use when agents edit local video safely with Kinocut. MCP, Python, and CLI flows use profiles, receipts, and eyes-free guardrails.
---

# Kinocut

Use Kinocut when an agent needs a structured video-editing surface instead of hand-writing FFmpeg commands. It exposes MCP tools, a Python client, and a CLI for editing, analysis, subtitles, audio, Hyperframes, layered compositing, and local repurposing workflows.

Published 2.6.0 serves 210 MCP tools / 180 CLI commands with `KINOCUT_TOOLS=all`; the default registration is an 18-tool default (an 8-tool hot path, eight operation families, and `list_operations` / `describe_operation`, which reach every operation). Inspect the installed schemas before using additions.

**Tool surface.** This plugin's own launch (`mcp.json`) registers the
18-tool default, and the `kino` CLI exposes its 180 commands independently.
A tool named below that is not in the default 18 is still reachable as an
operation: find it with `list_operations`, read its arguments with
`describe_operation` (`operation=<name>`), then call its family tool, for example
`video_ai_ops` with `operation="video_quality_check"` and `params={...}`. A tool
missing from the tool list is not unavailable. To register one as its own tool
instead, start the server with `KINOCUT_TOOLS=profile:<name>` (comma separated
for several) or `KINOCUT_TOOLS=all` (210 tools) and restart it. The profiles
that carry the tools named below are:
`profile:advanced` carries `video_composite_layers`, `video_hls_segment`;
`profile:ai` carries `video_acceptance_eval`, `video_body_swap`, `video_quality_check`, `video_release_checkpoint`, `video_salvage`, `video_verdict`;
`profile:audio` carries `sound_mix_render`, `video_duck_audio`, `video_mix_audio`;
`profile:editor` carries `video_crop`, `video_edit`, `video_export`, `video_fade`, `video_ingest`, `video_inspect_temporal`, `video_preflight`, `video_record_motion_acceptance`, `video_review_card`, `video_thumbnail`;
`profile:hyperframes` carries `hyperframes_remove_background`;
`profile:image` carries `image_analyze_product`;
`profile:intent` carries `video_cutfile_render`, `video_direct`, `video_direct_apply`, `video_estimate_operation`, `video_intent`, `video_qc_vision`, `video_review_decide`;
`profile:revideo` carries `revideo_install`, `revideo_materialize`, `revideo_render`, `revideo_render_job`;
If neither `list_operations` nor a profile has an operation, follow an
operation-specific fallback below; otherwise stop and report that it is
unavailable instead of retrying.
Desktop-local execution is available; native Android/iOS clients and a complete
browser processing application remain unimplemented. Recommended service/client
work is described in `docs/PLATFORM_PARITY.md`.

## Default path (do this first)

1. Call the MCP `video_doctor` tool, then `video_info` on the file. (The bundle launches through uvx, so there is no `kino` on PATH; to use the CLI, run `uvx --from kinocut==2.6.0 kino <command>`.)
2. For an unfamiliar task, call `list_operations` with a short query from the user's task (for example, "silence" or "face"), then `describe_operation` for the required inputs. Plan with `video_intent` for supported intents (optional `goal=` compiles a cutfile; a 360/desk/table/`x4` goal also proposes a `360_assembly_plan`). Check that the proposal actually satisfies the request before rendering.
3. Render (`video_cutfile_render`, `video_edit`, workflow, or a single engine tool). For 360: `video_review_decide` approve/reject on that plan, then render — never render a `proposed` plan. `.insv` is rejected; need a stitched 360 MP4. Guide: `docs/360_ASSEMBLY.md`.
4. `video-quality-check` / `assert_quality`. Sync `repurpose` and `shorts-package` fail-closed at score 80 unless skipped/`allow_fail`. Sync `repurpose` also refuses the package when its burned captions fail caption QA (`caption_qa_failed`: safe area, reading speed, timing); no flag skips that gate. When needed, `kino repurpose --legacy-captions` keeps the old caption placement on 16:9 and 1:1 variants, and their verdict then reports the captions as outside the safe area.
5. Human visual/audio review. Never treat a receipt as published. In Hermes, deliver every rendered clip by putting its `media_line` (`MEDIA:<abs_path>`) alone on its own line in your reply; Hermes Desktop renders it inline with full audio, QC facts, a safe-zone overlay toggle, and Approve/QC/Re-cut buttons (other channels send the video natively). When an HTML contact-sheet fallback is needed, call `video_review_card` (family `video_edit_ops`) and put its `preview_directive` (`::preview{file="<abs_path>"}`) alone on its own paragraph without bold or code formatting.

Always keep paths as exact absolute paths (never rewrite them to `~/`): Hermes resolves `~/` relative to the session working directory, which breaks media attachments and preview directives.

Depth (rescue, salvage, composite, Hyperframes, thin sound S12): `docs/TOOLS.md`, `docs/RESCUE.md`, `docs/WORKFLOWS.md`. Workflow allowlist: probe, trim, resize, convert, crop, add_text, merge, composite_layers, burn_in.

Load the relevant guide when needed. Use source evidence for editorial choices; preserve names, numbers, negation, and qualifications. Report missing evidence or unsupported actions instead of inventing source claims, timestamps, or capabilities. A planning tool proposes an edit; its existence does not mean the required detector or model has run. Code owns timing, transforms, validation, and execution; human review remains separate from model judgment.

## Showing a cut in Hermes Desktop

Every media-writing tool returns `media_line` (`MEDIA:<abs_path>`) and a lightweight `review` summary. Reply with `MEDIA:<abs_path>` alone on its own line so Hermes Desktop renders the native inline QC player (`TOOL_MEDIA_RENDERER_AREA`, with audio, safe-zone overlay toggle, and one-click Approve & export / Run QC / Re-cut buttons) and chat channels deliver the file natively. Trim, merge, and shorts also return an HTML `review_card` / `preview_directive`; for any other cut, call `video_review_card` when an explicit HTML contact sheet is needed and put its `preview_directive` alone on its own paragraph (never wrapped in markdown formatting). Approve & export asks you to run `video_release_checkpoint` (`video_ai_ops`) on the cut, and only if it passes, `video_export` (`video_edit_ops`) to `<name>-final.mp4`. Do both; if the gate fails, report the failed checks instead of exporting.

## Reviewing a cut on a paired TV

Require `ui.show_media` on the paired TV. Run `kinocut.tv_preview.prepare_tv_review_payload`, then use `tv_review_messages` to bind TV-reachable HTTP(S) URLs for the proxy and QC sheet. Send both via `gadget_action`; never send local paths or start a media server. Use the decision card with `gadget_ask` when supported, or require `APPROVE <review_id>` or `REJECT <review_id>` from the paired TV. In the process that prepared the review, call `consume_tv_review_decision` with the originating ID. Run the release checkpoint only on the returned approved cut and export only on pass. If the TV path is unavailable or when running against a pinned 2.0.1 wheel where `kinocut.tv_preview` is not installed, fall back to `video_review_card` (family `video_edit_ops`, `profile:editor`) and return its `preview_directive` on its own line.

## Beat-locked trim, audio sync, and TV preview fallback

- **Beat-locked cuts (`trim --bpm` / `kinocut.music_grid`):** Use `kino trim clip.mp4 --bpm 120 --fps 30 --offset 0.0 -s 1:1:0 -d 4:0:0` or `kinocut.music_grid` for rational `bar:beat:sub` cuts without cumulative rounding drift. Against a pinned 2.0.1 wheel where `--bpm` or `kinocut.music_grid` is absent, convert beat positions to seconds and use `video_trim` or `kino trim -s SEC -d SEC`.
- **Onset alignment & mix audition (`kinocut.audio_sync`):** Use `kinocut.audio_sync` (Python surface; no new MCP tool) to detect kick/snare/hat onsets, align hits with `pocket_lock`, `both`, or `avoid_masking`, and export A/B audition proxies against one picture. Against a pinned 2.0.1 wheel where `kinocut.audio_sync` is absent, fall back to `video_mix_audio` (family `audio_ops`) with explicit timestamps and human listening review.
- **TV preview (`kinocut.tv_preview`) fallback:** When `kinocut.tv_preview` is unavailable on a pinned 2.0.1 wheel or no paired Hermes Gadget TV exposes `ui.show_media`, fall back directly to `video_review_card` (family `video_edit_ops`, `profile:editor`) for inline human review before `video_release_checkpoint` and `video_export`.

## Edit-Bay cinema-glass review GUI & `kino theme`

- Use `video_review_card` (compact QC card), `write_review_surface` / `write_blinded_review_surface` (`review.html` with shared `kinocut-fonts.css` with `B` switching bays and `Shift+B` opening the Bay Inspector), or `build_ab_audition` (`kinocut.audio_sync`) for zero-network human review across every MCP host.
- Theme selection is shared via `kino theme` (`list`, `status`, `set`, `mode`, `solid`, `css`, `omarchy`), supporting `silver-halide`, `ecn2-bath`, `safelight-fixer`, and `omarchy` (live Arch/Hyprland follow with `ecn2-bath`/`dark` fallback). On uvx-only hosts, run `uvx --from kinocut==2.6.0 kino theme status`.
- On Omarchy, `kino theme omarchy --install` hooks the theme switch so open pages follow the desktop theme, adds the `Kinocut Studio` launcher entry and links this skill into every agent skill directory (`kino theme omarchy --remove` undoes it). `kino review-ui --open --media <clip>` opens the Edit Bay on a clip; `--latest-recording` takes the newest screen recording.

## When the user just says what they want

Pass the user's words verbatim to `video_direct(input_path=ABS_PATH, direction=WORDS)`
(default surface: `video_plan_ops` with `{"operation": "video_direct", "params": {...}}`).
Read the plan's assumptions back in one sentence. Mention unrecognized words.
Ask the plan's single question if present. Resolve it with the user's words and
review the updated plan. After the user says yes, call
`video_direct_apply(plan=PLAN, confirm=true)`. Inspect the receipts and final video.
Never invent parameters or claim that a plan has rendered. Use `audio_path` only
for a voice memo without text; it invokes optional local transcription.

## Native MCP 2.x

Kinocut 2.6.0 runs on `mcp>=2.3,<3` and supports MCP 2.x natively across stdio and Streamable HTTP:

- **Form elicitation:** Elicitation-capable clients prompt before `video_direct_apply(confirm=False)` runs or an `output_exists` overwrite replaces a file; declines, cancels, and transport errors fail closed. Other clients retain dry-run and refusal responses.
- **Stage-named progress:** Emits `starting`, `palettegen`, `normalize`, `filtergraph`, `encode`, `render`, and `complete` without breaking 1-arg or 2-arg callbacks.
- **Async task lifecycle:** Task-augmented `tools/call` jobs run in a bounded in-memory store (`MAX_ACTIVE_TASKS=8`, `MAX_STORED_TASKS=64`) exposing `tasks/get`, `tasks/list`, `tasks/result`, and `tasks/cancel`.
- **Metadata and cache hints:** `serverInfo` declares `websiteUrl` (`https://kinocut.dev/`) and PNG/SVG `icons`; `2026-07-28` list responses include `cache_hints`.

## Vision review and network permission

Keep `KINOCUT_VISION_MODE=off` (the default). Prepare images with `video_thumbnail`
or `video_qc_vision`, then use the host's configured vision model to inspect them.
Use `image_analyze_product(use_ai=false)` for local colors. The host owns local or
hosted inference and fallback; Kinocut's MCP process does not inherit that routing.
Keep host observations separate from Kinocut's unevaluated semantic QC status.
Do not invent a visual pass when no model or human has inspected the frames.

The optional legacy product adapter requires explicit operator `local` or
`remote` mode and speaks the Anthropic-compatible Messages protocol. Local mode
requires a loopback endpoint and never enables the separate fixed cloud QC
worker. Credentials and tool arguments cannot override `off`. See
[the vision and network policy](https://github.com/KyaniteLabs/kinocut/blob/v2.6.0/docs/VISION_PRIVACY.md) before enabling either adapter.

Hyperframes telemetry and passive update checks default off. Kinocut removes known
provider credentials from its child environment and disables implicit capture/snapshot
model analysis. With telemetry off, previews require verified CLI 0.8.104 or 0.8.140.
Docker rendering and other preview versions require explicit operator telemetry consent;
do not enable consent on the operator's behalf. These controls do not sandbox project
assets or requested network access. See the vision/network policy for the limits.

## Revideo local code-video flow

Use `revideo_materialize`, `revideo_install`, and `revideo_render` when the
caller needs an inspectable staged project. Use `revideo_render_job` for the
same guarded steps in one call. A supplied scene is trusted executable
TypeScript: inspect it before use and never run untrusted scene code. Dependency
installation may access npm. Telemetry defaults off; only explicit operator
`KINOCUT_REVIDEO_TELEMETRY=true` enables it. Rendering runs locally against Kinocut's pinned
template. The render receipt binds observed media and output bytes to the exact
bounded on-disk job-file digest. `.mp4`, `.webm`, and `.mov` select pinned MP4,
WebM, and ProRes 4444 exporter modes and are verified before publication. Verify the receipt against the output bytes, run `video_quality_check`
and `video_release_checkpoint`, then require human visual review.

## Start Here

- Read `../../README.md` for runtime requirements, network disclosures, and the safety contract.
- Call `video_doctor` (CLI: `uvx --from kinocut==2.6.0 kino doctor`) before FFmpeg / Hyperframes / AI extras.

## Choose A Surface

- MCP: use the pinned server that the host already starts from this plugin's `mcp.json`. Do not install a second copy or modify another host's configuration.
- CLI: best for direct local edits, quick diagnostics, `composite-layers --dry-run`, batch jobs, and CI-friendly JSON output.
- Python client: best for repeatable pipelines that need structured results, output paths, and saved layer-plan receipts.

## 360 dual-cam assembly

Use when the source is a **stitched equirect 360 MP4** from any camera (Insta360, Ricoh Theta, GoPro MAX, DJI Osmo 360, …) and the ask is two virtual cameras as split / switch / PiP / single.

1. `video_intent(verb="reformat_vertical", goal="desk 360 split 9:16", source=ABS_PATH)` or `Client.propose_360_assembly(...)`.
2. Show cameras, layout, and storyboard stills. Do not invent yaw/pitch.
3. `video_review_decide` / `Client.decide_360_assembly` with `approve` or `reject`.
4. Render only an approved plan (`Client.render_360_assembly` or `video_review_decide` + `output_path`).

There is no `video_360_*` MCP tool and no `kino 360` command. `kino intent reformat_vertical --goal "desk 360 split 9:16" --source PATH`
also proposes a nested `sphere_plan`. Save that plan as its own JSON artifact;
after actual human review, `kino review-decide PLAN.json accept --output OUTPUT`
approves and renders it. `reject` never renders; changed source identity blocks
rendering. Director hooks accept an injected JSON proposer; a configured model
name alone does not execute a model. Cloud proposals require `allow_cloud`;
directors never write pixels.

## Operator parity

- Timed audio: `video_mix_audio`, CLI `mix-audio --sounds JSON`, and
  `Client.mix_audio` use one AAC encode and copy the picture. Gains can clip;
  listen before delivery. CLI `duck-audio` joins existing `video_duck_audio` and
  `Client.duck_audio`; neither provides governed audio-bed receipts or automatic
  delivery loudness normalization.
- Encoding: `trim --accurate`; `convert --two-pass --target-bitrate KBPS`
  (MP4/MOV); `fade --crf`; and `add-audio --mix --duration-policy loop_audio`
  map to shared controls. Mixed `pad_audio` remains unsupported.
  `normalize-audio --lufs --lra --true-peak-dbtp --fade-seconds` exposes loudness
  and boundary-fade controls; verify the resulting soundtrack and delivery spec.
- Frame extraction: omitted timestamps use smart sampling when available,
  otherwise 10% of duration. Pass explicit zero for the first frame.
- HLS: CLI `hls-segment` joins `video_hls_segment`/`Client.hls_segment` for local
  packaging; it does not publish or host a stream.
- Estimates: `video_estimate_operation`, CLI `estimate`, and
  `Client.estimate_operation` return local heuristics, dimensionless cost units,
  and no billing currency. Do not present them as measured cloud latency/cost.

## Product / object matte (published in 1.15.1; current in 2.6.0)

The optional object-matte extra is available in published 2.6.0. Use the **existing** `hyperframes-remove-background` / `hyperframes_remove_background` command. Default model is people. For catalog SKUs, jewelry, bottles, shoes, packaging, or anything that is not a person:

1. `hyperframes_remove_background(info=true)` — lists models, no download.
2. The optional extra belongs in the server's uvx arguments, pinned to the same version as `mcp.json`: replace its `kinocut==2.6.0` argument with `kinocut[object-matte]==2.6.0`. Installing the extra in a separate Python environment does not affect the uvx server. Have the operator configure this extra before using `model="birefnet-general"`.
3. Optional `--mask-interval 3` on product video. Optional equipment overlay for leftover turntable/stand/tripod/sweep.
4. Composite onto a shop plate with `composite-layers`. Keep every `src` inside the spec directory.

Do **not** invent `video_product_matte`; this is not a new MCP tool. Do **not** fall back to the people model when the object extra is missing. Guide: `docs/PRODUCT_MATTE.md`. Example: `examples/product-matte/`.

## Dedicated Video Rescue

Use `video_rescue_*`, `rescue-*`, or `Client.rescue_*` when the request is to fix one local
clip while preserving its source, story, and timeline.

Required sequence:

1. Call plan and save the plan artifact.
2. Present `safe_repairs`, `recommendations`, `unavailable_repairs`, `blocked_repairs`,
   previews, package intents, capabilities, and estimate to the user.
3. Inspect the plan before render. Obtain or infer explicit approval only for IDs in
   `safe_repairs`; omitting the ID list means all safe IDs in the reviewed plan.
4. Call render with exactly those approved safe IDs.
5. Inspect the render receipt, then report package paths, unavailable sidecars, integrity,
   gating verification, privacy, resume, and cleanup state.

Never render directly from an unreviewed plan. Never add recommendation IDs, unavailable
IDs, or blocked IDs to approval. Never use cloud tools, burn rescue captions, rewrite the
source, or treat `unavailable` as automatic failure. A cancellation or verification failure
must remain unpromoted or quarantined.

## Deterministic AI-video Inspection

Use `video_ingest`, `video_preflight`, and `video_inspect_temporal` (or their flat CLI and
Python equivalents) when generated footage needs evidence before an edit decision. Ingest
first, then address the asset by its returned hash. Never replace that asset id with a host
path or construct an `AssetRecord` at the public boundary. Temporal inspection returns the
full sampled-frame and motion-strip package, deterministic findings, and explicit unavailable
provider capabilities. Provider absence is expected and must not trigger a download or a
network fallback.

The report also retains chronological `motion_coherence` measurements, coverage,
gaps and advisory transitions. Review every flagged interval and intended cut, then
watch the complete assembled film. Python `Client.record_motion_acceptance(...)`,
published MCP `video_record_motion_acceptance`, and CLI `record-motion-acceptance`
record the separate source/report-bound viewing attestation and dispositions.
CLI accepts either inline `--report-json JSON` or `--report-file PATH` (UTF-8 JSON,
bounded for longform producer output). Watched intervals and dispositions also
support `--watched-intervals-file` and `--dispositions-file` instead of their
inline JSON flags. File admission uses dedicated producer/evidence-count byte
caps; inline JSON retains its 1 MiB cap and OS argument limits;
incomplete viewing or an unresolved `needs_fix` cannot grant acceptance. See
`docs/QUALITY_EVIDENCE.md`. The receipt records a human attestation, not a score
that proves someone watched or approved the film. MCP/CLI nest the hashed receipt
under `receipt`; `attestation_verified_by_system` remains false. Require explicit
human inputs; never invent viewing, reviewer identities, dispositions, or approval.

## Governed AI-video Review and Salvage

Use `video_verdict`, `video_acceptance_eval`, `video_body_swap`, and `video_salvage` (or
their flat CLI and Python equivalents) for exact-asset editorial decisions and derivative
recovery. A non-approved verdict may capture agent analysis, but an approved disposition
must bind an active, exact human decision with explicit requirement, role, and artifact
evidence. Acceptance evaluation is derived rather than an approval action, and every
salvage output starts in a fresh non-approved review slot.

Never invent a decision id, pass an unstored approval, or look for a force/override route.
Body swap rejects duration mismatch unless the caller chooses an explicit policy. Salvage
requires an existing private project, a stored source asset, a bounded recipe policy, and
an exact acceptance-spec id.

Acceptance evaluation takes active stored `acceptance_spec_id` and `verdict_ids`, never
caller-built evidence objects. Public body swap always takes `project_dir` first and both
source paths must resolve to active assets in that exact project.

Read `docs/AI_VIDEO_REVIEW_AND_SALVAGE.md` before operating this workflow. Treat every
derivative as new non-approved work and keep the explicit human visual/audio gate before
publication.

## Post-Rescue Planning

Use the matching `video_*` MCP tool, flat CLI command, or `Client` method when the request
needs semantic retrieval, ordinary cleanup edits, subject-aware transforms, restoration,
composition, creative coordination, or remote egress. Pass JSON-compatible evidence and
intent; present the returned plan and diff before any separate render step.

Never invent source descriptions, hide uncertainty, infer approval from a plan, or treat a
missing local executor as permission to use a cloud provider. Remote work requires a separate
egress manifest and approval. A planner that lacks evidence or capability must abstain.

## Layered Compositing

For `video_crop`, use upright display-pixel coordinates. Explicit width and height
must be even; percentage crops derive even encoded dimensions while preserving
pixel offsets. `video_fade` measures the bounded primary-picture window, including
delayed starts; a longer audio tail does not define the visible fade window.

Use `composite-layers` / `video_composite_layers` when the edit is an ordered stack of image, video, or solid layers, especially lower thirds, picture-in-picture variants, blurback plates, masks/mattes, or platform-specific layout variants.

Prefer this path over raw FFmpeg filtergraphs when an agent needs transforms, opacity, start/duration windows, mask/matte alpha sources, or a receipt that can be reviewed before publishing.

Plan-first flow:

1. Write a JSON spec with `canvas`, ordered `layers`, and explicit output.
2. Run `kino composite-layers --spec layers.json --dry-run --save-layer-plan layer-plan.json`.
3. Inspect the layer plan for source hashes, filtergraph hash, transforms, rotation/pivot, blend modes, timing windows, and masks.
4. Render only after the plan looks right.
5. Run `video-quality-check`, `storyboard` or `thumbnail`, and `video_release_checkpoint`.

The compositor supports allowlisted full-canvas and positioned blend modes (`multiply`, `screen`, `overlay`, `darken`, `lighten`) with opacity and timing windows; receipts remain `layer_plan` v2. Non-`normal` blends support opacity and `start`/`duration` windows in two geometries: full-canvas at `{0,0}` without explicit sizing, or a positioned rectangle with both positive integer `width` and `height` and an integral nonnegative in-canvas position. RGB blending avoids applying color arithmetic to subsampled chroma planes. Scale, rotation/pivot, mask/matte, fractional positions and out-of-canvas rectangles remain deferred and fail closed with `unsupported_blend_geometry`. Video layers and video masks begin playback at their declared start. Keep all sources and masks inside the spec directory. Output is video-only; `anchor` is a position alias distinct from `pivot`. Rotation + mask, audio compositing and full NLE adapters remain deferred. Inspect the receipt before human review; do not treat this as a full NLE replacement.

## Agent Workflow Engine

When the edit is a multi-step job (not a single tool call), use the workflow engine to plan, validate, render, recover, and prove it from one JSON job-spec — through `video_workflow_*` (MCP), `workflow-*` (CLI), or `Client.workflow_*` (Python). Ops are a small allowlist (`probe | trim | resize | convert | crop | add_text | merge | composite_layers | burn_in`) bound to vetted engines; media references are symbolic (`@sources.*`, `@work/*`, `@outputs.*`) and workspace-confined; everything fails closed. See `../../docs/WORKFLOWS.md`.

Plan → validate → render → inspect → resume:

1. `workflow-validate --spec job.json` — cheap structural gate; renders nothing.
2. `workflow-plan --spec job.json --save-plan plan.json` — dry-run op graph + source probes/hashes; renders zero media.
3. `workflow-render --spec job.json --save-receipt receipt.json` — execute sequentially; emit a provenance receipt (per-step hashes, cleanup manifest, determinism caveat). Add `--all-variants` for batch variants.
4. `workflow-inspect --receipt receipt.json` — read-only integrity re-check + human-review pointers before trusting a receipt.
5. `workflow-render --spec job.json --resume receipt.json` — resume a job that failed with intermediates kept (fail-closed on a changed spec).

Receipts store workspace-relative paths only — keep specs and example receipts free of home paths, usernames, and tokens.

## Workflow

1. Inspect the input first: the MCP `video_info` tool (CLI: `uvx --from kinocut==2.6.0 kino info <file>`).
2. Make a low-risk plan: trim, resize, normalize audio, subtitles, overlays, effects, or Hyperframes render.
3. Prefer previews or dry-run manifests before expensive or destructive exports:
   - `preview` for quick visual review.
   - `repurpose-plan` before `repurpose`.
   - Hyperframes `inspect`, `snapshot`, or `still` before full render.
   - For saved shorts plans: `shorts-plan-show` → `shorts-review` → `shorts-render` → `shorts-package`.
   - For thin sound: `sound-capabilities` then `sound-plan-validate` / `sound-voice-batch` / `sound-mix-render` / `sound-qa-loudness` / `sound-qa-asr` (or `kino sound <action>`).
   - Supply numeric values for sound durations, gains, loudness and profile versions; booleans are rejected before coercion. Explicit invalid plans cannot select the example plan. Typed plans are revalidated; see `docs/SOUND_INPUT_VALIDATION.md` for field-specific compatibility rules.
   - Real ASR uses a hashed audio/reference request and explicit root; retain its transcript ZIP and report mismatches honestly. Cached local Whisper only; no automatic downloads. Legacy hash-only calls are simulations. See `docs/SOUND_ASR_REQUESTS.md`.
   - For real mono/stereo PCM16 loudness QA, supply `SoundLoudnessRequest` plus project root and inspect `within_tolerance`; successful measurement can be noncompliant. FFmpeg is required, and the no-input fixture is labelled as a demo. See `docs/SOUND_LOUDNESS_REQUESTS.md`.
   - For retained mono/stereo mastering, supply `SoundMasterRequest` and explicit root to `sound-master-render`; see `docs/SOUND_MASTER_REQUESTS.md`. Inspect the verified ZIP, actual normalization mode and measured final policy compliance, then listen before release. Input channels are preserved; existing output is never replaced.
   - For actual local EN/ES caption speech, supply a hashed `SoundDubRequest` and explicit project root to `sound-voice-batch`; see `docs/SOUND_DUB_REQUESTS.md`. V2 adds explicit `close_mic_dry` or `off_screen_distance` profiles (`docs/SOUND_SPEECH_SPATIAL.md`); inspect processed cue hashes and use the retained mix manifest. This optional eSpeak NG path does not translate, clone voices or apply mastering; legacy plan mode remains a labelled synthetic demo.
   - For supplied-media mixing, pass a persisted request plus explicit project root to `sound_mix_render`, or use `sound-mix-render --request-json request.json --project-root .`. Verify the ZIP receipt and decoded media; assembly is not loudness mastering or human listening acceptance. See `docs/SOUND_MIX_REQUESTS.md` for format, filesystem, cancellation and resource limits.
   - For track/bus gain, pan and mute/solo, use version2 with explicit cue-track bindings; see `docs/SOUND_ROUTING_REQUESTS.md`. V2/V3 support envelopes, sends and final bus sidechains (`docs/SOUND_AUTOMATION_REQUESTS.md`, `docs/SOUND_SEND_REQUESTS.md`, `docs/SOUND_SIDECHAIN_REQUESTS.md`). Inspect graph hashes, independent source-window evidence and the separate measured sidechain summaries. Send cycles and unsupported parameters/effects are rejected.
   - For supplied ambient layers, use version3 with ordered layer/source bindings and explicit pad or crossfaded loop fill; see `docs/SOUND_LAYER_REQUESTS.md`. Layer ducking uses a pre-send/fader detector; final bus sidechains use fixed post-send/fader detectors. Inspect both completed releases and truncated recovery, with each effect's hash and measured summary. Bed ducking affects only the separate bed. Scene schedules remain unsupported. Listen to seams and gain recovery before acceptance.
   - For mixed source rates, use version4 with required `source_resampling.profile: soxr_vhq_pcm16_guarded_v1`; see `docs/SOUND_RATE_CONVERSION.md`. It normalizes clips, bed and layers before trimming/routing and preserves original source identities. Same-rate copies need no backend; rate changes require FFmpeg/libsoxr with no fallback. Verify conversion hashes and all source-window evidence. Channel conversion, other sample formats and dither remain unsupported.
   - Cue in/out points select source samples before placement and crossfades; post-roll must remain inside that selection. Verify `source_windows` in the receipt. A ducked bed adds to existing ambience clips.
4. Produce release artifacts before publishing:
   - `video-quality-check`
   - `storyboard` or `thumbnail`
   - `video_release_checkpoint` through MCP or `Client.release_checkpoint()` through Python
5. Ask for human visual/audio review before treating generated media as final.
   Stream-shorts packages still require a separate listening gate (G004); automation does not close it.
   Do not claim full-episode sound completion from the thin S12 public join alone.

## CLI Examples

These need the CLI on PATH (for example `pip install kinocut==2.6.0`); under the uvx bundle prefix each with `uvx --from kinocut==2.6.0`.

```bash
kino doctor
kino --format json info interview.mp4
kino trim interview.mp4 -s 00:02:15 -d 45
kino video-ai-transcribe clip.mp4 --output captions.srt
kino subtitles clip.mp4 captions.srt
# subtitles accept .srt, .vtt, or authored .ass; SRT/VTT render dimension-aware.
# --caption-profile vertical|horizontal|square lays captions out for the safe area and
# reports the caption verdict; the default style and placement stay otherwise.
# Add --style "FontSize=24,PrimaryColour=&H00FFFFFF&" to override force_style;
# omit --style to preserve an authored .ass file's PlayRes, styles, and positions.
kino resize clip.mp4 --aspect-ratio 9:16
kino composite-layers --spec layers.json --dry-run --save-layer-plan layer-plan.json
kino composite-layers --spec layers.json -o composite.mp4 --save-layer-plan layer-plan.json
kino video-quality-check clip.mp4
kino repurpose-plan clip.mp4 --platforms youtube-shorts instagram-reel tiktok
kino repurpose clip.mp4 --platforms youtube-shorts instagram-reel tiktok
# Saved-plan stream shorts (after a plan exists under PLAN_DIR):
kino shorts-plan-show PLAN_DIR --format json
kino shorts-review PLAN_DIR --candidate-id candidate_01 --decision approve
kino shorts-render PLAN_DIR --candidate-id candidate_01
kino shorts-package PLAN_DIR --candidate-id candidate_01
# Thin sound public join (local-first; not full-episode completion):
kino --format json sound-capabilities
kino --format json sound plan-validate
kino --format json sound-voice-batch
kino --format json sound-qa-loudness
```

## Python Example

```python
from kinocut import Client

video = Client()
plan = video.composite_layers(
    "layers.json",
    output="composite.mp4",
    save_layer_plan="layer-plan.json",
    dry_run=True,
)
```

## Plugin runtime

The host starts the server from the bundled, version-pinned `mcp.json`. Use the
available MCP tools directly. CLI and Python examples apply only when those
surfaces are already available; do not install them from this skill.

## Guardrails

- Do not publish or hand off media without a quality check and human review.
- Prefer structured Kinocut tools over raw FFmpeg shell commands; use `composite-layers`/`video_composite_layers` for ordered layer stacks instead of hand-written filtergraphs.
- Keep output paths explicit so generated media is easy to inspect.
- Prefer new output paths; never target existing source files, credentials, sessions or agent configuration directories.
- For Hyperframes, verify project structure and rendered snapshots before full video export.
