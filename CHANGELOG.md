# Changelog

All notable user-facing changes should be recorded here.

This project follows a simple release-note style:

- `Added` for new capabilities.
- `Changed` for behavior changes.
- `Fixed` for bug fixes.
- `Security` for vulnerability fixes.

## Unreleased

### Added

- **Voice-editing previews, exports and receipts (V04 of the KLH-278 epic).** `kinocut.conversation.previews` binds every
  preview to the revision it was asked for: a late preview of an older revision never replaces the current one, and a
  preview shown before an edit reads `stale` afterwards. `kinocut.conversation.exports` journals a revision-bound
  export authorization (source identity, revision, removal ranges, output profile version, and the preview identity
  only when the user saw one); an edit that lands while the preview is preparing cannot retarget it. Publication goes
  through the existing staged writers, so cancel/complete races, worker death, disk exhaustion and a lost receipt
  after publication reconcile from the observed state before any retry and never publish twice.
  `kinocut.contracts.export_receipt` is the `ExportReceipt` v1 record of what an export was bound to and produced,
  kept separate from the human-only review decision. No public CLI/MCP tool changed.
- **I7 objective checks and the seeded protocol sequences (`benchmarks/voice/`).** `objective_checks.py` exports each
  fixture cut through the kernel path and judges the published file: full decode, H.264/yuv420p at the source
  dimensions, CFR equal to the source, one video and one AAC stream at the source's rate and channels, and on a
  frame-ID fixture the exact retained frame ids with audio onset within one output frame. `protocol_sequences.py`
  generates the frozen cohort (seed 20261222, 10,000 sequences) and checks seven per-step invariants; a failing
  sequence id replays alone. `make_fixture.py`, `frame_ids.py` and `tracer.py` are the V01 oracle harness.
- **Voice contract documents.** `docs/voice/V01_CONTRACT.md`, `docs/voice/VERIFIER_PROTOCOL.md`,
  `docs/voice/RUNTIME_MANIFEST.json`, ADR `0010-voice-desktop-local-then-native-phone.md` and its sequencing
  section in `docs/PLATFORM_PARITY.md`.

### Fixed

- **`kinocut edit` accepts the documented `{"clips": [...]}` sequence shortcut.** The CLI used to validate the payload
  as a full `Timeline` before the engine could expand the shortcut, so the shortcut was unreachable from the CLI; a
  dict payload now reaches `edit_timeline`, which expands and validates it. An invalid shortcut is still reported as
  a validation error.

### Security

- **Pinned identity for the optional model extras (`transcribe`, `stems`, `lfm3-audio`).** `openai-whisper==20250625`
  and `demucs==4.0.1` replace the version floors in every extra that lists them; the default install is unchanged and
  the three extras stay optional. `kinocut/ai_engine/model_identity.json` records, one row per path, the source, the
  exact version or revision, the sha256 of each weight file as the package obtains it, the licence id with the URL
  of its text, and the LFM3-Audio-2B revenue-threshold flag. The LFM3-Audio-2B loader now checks that record before
  `from_pretrained`: both weight files and the nine Python files that `trust_remote_code` runs must match the pinned
  revision `58b8831d765fdb2e68e67595b0ff638616c7f8ce`, and a snapshot holding any other or additional Python file is
  refused with `lfm3_audio_snapshot_mismatch`. `scripts/check_model_paths.py` measures each path on a committed
  fixture.

## 2.6.1 - 2026-12-29

Kinocut 2.6.1 fixes the runtime, family-dispatch, discovery, and live-verification gaps found during
post-2.6.0 end-to-end verification and comorbidity probes (`#1057`/`#1058`, `#1059`/`#1060`), and ships
five zero-quality-loss internal optimizations (`#1061`). No MCP/CLI schemas or tool counts change.

Full release notes: [2.6.1 release notes](docs/status/2026-12-29-2.6.1-release-notes.md).

### Agent-facing release summary

- **What agents can do now:** Elicit `video_direct_apply` and `output_exists` approvals consistently
  across both the default 18-tool family surface (`core`) and `KINOCUT_TOOLS=all`, including
  existing-target plans (overwrite then confirm) and task-augmented background calls (`tasks/call` with
  elicitation and stage-named progress over the standalone connection channel), while getting 105× faster
  warm `list_operations()`, O(1) family dispatch, and faster `video_doctor`, `release_checkpoint`, and
  multi-clip merges with zero quality tradeoffs.
- **What got safer:** `tasks/cancel` cooperatively stops live `process_guardian` and `ffmpeg` subprocesses
  promptly with no orphaned encoders or partial output files (`#1059`, `#1060`); `_TaskStore` isolates tasks
  per MCP session (`mcp-session-id` header or weak-referenced connection) so concurrent clients cannot
  inspect or cancel each other's tasks; family dispatch emits a single `starting`/`complete` envelope on
  mutating ops and zero progress notifications on read-only ops; GitHub Pages publishes
  `.well-known/mcp.json` and `.well-known/api-catalog` (`#1057`, `#1058`) with live HTTP 200 targets and
  full path triggers; and `claims-live.yml` fails closed on live GitHub Pages discovery assets and owned
  Homebrew tap drift (`#1060`).
- **Compat note:** MCP tool count stays **210** (`all`) / **18** (default) with byte-identical tool input
  schemas, CLI command count stays **180**, all five internal optimizations preserve exact
  output/error/check parity without compression or quality tradeoffs (`#1061`), and compatibility shim
  `mcp-video` advances to `1.6.32` pinning `kinocut==2.6.1`.

### Fixed

- **Pages discovery and family-dispatched elicitation (`#1057`, `#1058`, `4e0d72c4`).** Enabled
  `include-hidden-files: true` in `pages.yml` so `.well-known/mcp.json` and `.well-known/api-catalog`
  deploy to GitHub Pages, and intercepted family-dispatched `video_direct_apply` and `overwrite` calls in
  `_ContractMCPServer`.
- **Cooperative task cancellation and standalone MCP `Context` (`#1059`, `#1060`, `15dffc85`).** Added
  `OperationCancelledError` and a `ContextVar`-bound cancel event polled in `run_bounded()` and
  `ProcessTree.wait()`, wired `_BackgroundTaskContext` to route elicitation and progress over the live
  standalone channel (`related_request_id=None`), and scoped `_TaskStore` per session.
- **Family progress, `video_direct_apply` overwrite ordering, `.well-known/api-catalog`, and live claims
  (`#1059`, `#1060`, `15dffc85`).** Extracted `_wrap_delegated_tool()` so family dispatch delegates progress
  and review envelopes strictly to the member tool; ordered `_maybe_elicit_overwrite` before
  `_maybe_elicit_direct_apply` on both `core` and `all`; updated `.well-known/api-catalog` hrefs to live
  GitHub Pages URLs and expanded `pages.yml` path triggers; and extended `claims-live.yml` with
  `--check-pages` and fail-closed owned Homebrew tap pin checks.

### Changed

- **Zero-loss performance optimizations (`#1061`, `8876e01c`).** Eliminated quadratic `SURFACE._sync()` in
  `tool_registry.py` (`list_operations()` warm `52.6 → 0.5 ms`, `load_operation_tool()` ×20
  `37.8 → 0.0 ms`); parallelized independent doctor probes (`run_diagnostics()` warm `212.5 → 159.9 ms`);
  reused `_FFPROBE_JSON_CACHE` on hits in `_get_video_duration()` and ran `release_checkpoint` review
  artifacts concurrently (`405.8 → 342.9 ms`, 6 → 5 spawns); skipped unnecessary Pydantic model subclassing
  for non-numeric tools (`add_tool()` ×210 `213.1 → 196.3 ms`); and added deduplicated bounded parallel
  `probe_many()` in `engine_merge` (`_resolve_merge_infos()` ×6 clips `251.5 → 96.2 ms`).

## 2.6.0 - 2026-12-29

Kinocut 2.6.0 brings native MCP 2.x capabilities to the server without changing existing tool schemas or the
synchronous Python API, and rolls in the post-2.5.2 hardening and CI reliability improvements. Agents can
approve sensitive actions through client-native form elicitation, read stage-named progress notifications,
run task-augmented tool calls asynchronously, cache list responses on `2026-07-28`, and inspect Kinocut's
website URL and PNG/SVG icons in `serverInfo`.

Full release notes: [2.6.0 release notes](docs/status/2026-12-29-2.6.0-release-notes.md).

### Agent-facing release summary

- **What agents can do now:** Use MCP 2.x natively over stdio and Streamable HTTP — approve
  `video_direct_apply` and `output_exists` overwrites via client-capability-gated form elicitation, read
  stage-named progress notifications (`starting`, `palettegen`, `normalize`, `filtergraph`, `encode`,
  `render`, `complete`), run task-augmented `tools/call` jobs through `tasks/get`, `tasks/list`,
  `tasks/result`, and `tasks/cancel`, benefit from `cache_hints` on `2026-07-28` list methods
  (`ttlMs=300000`), and inspect `websiteUrl` (`https://kinocut.dev/`) and PNG/SVG `icons` in `serverInfo`.
- **What got safer:** `video_edit` timeline loading restricts local file reads to `.json` paths validated
  through `_validate_input_path` with a `2 MiB` cap and sanitized errors (`#1044`); `kino audio-waveform -o`
  writes atomically; `glitch`, `pixelate`, and `morph` transitions preflight matching clip dimensions;
  extensionless `@work/` intermediates default cleanly to `.mp4` while preserving `render_dag`; malformed
  inputs across six modules raise typed `MCPVideoError` with `exception_kind(exc)` instead of raw
  tracebacks or caller-string leaks; `_head_decode_packets` converts unexpected `StopIteration` into a typed
  unmeasurable refusal; `tests/test_linux_inode_reuse.py` retries fresh files under parallel xdist workers;
  and GitHub Pages builds fail closed on public-claims verification (`#1042`) alongside proxy reporting for
  path-filtered required checks (`#1046`).
- **Compat note:** MCP tool count stays **210** (`all`) / **18** (default) with byte-identical tool input
  schemas, CLI command count stays **180**, `kinocut.server_tools_direct.video_direct_apply` remains
  synchronous for Python callers, non-elicitation MCP clients receive existing dry-run and `output_exists`
  behavior unchanged, and all MCP 2.x features work identically across `mcp>=2.3,<3` (verified on both
  `2.3.0` and `2.4.1`). Compatibility shim `mcp-video` advances to `1.6.31` pinning `kinocut==2.6.0`.

### Added

- **MCP 2.x server metadata and cache hints.** Declared `website_url="https://kinocut.dev/"`, verified
  PNG (`512x512`) and SVG (`any`) icons, and default `cache_hints` (`tools/list`, `prompts/list`,
  `resources/templates/list` at `300_000 ms` `public`; `resources/list` at `60_000 ms` `private`). Emitted
  on `2026-07-28` and sieved cleanly on older protocol revisions. (#1050, #1051)
- **Capability-gated MCP form elicitation.** Added `kinocut/server_elicitation.py` and intercepted
  `video_direct_apply(confirm=False)` and `output_exists` overwrites in `_ContractMCPServer`. Clients
  without elicitation keep existing dry-run and refusal responses; declines, cancellations, and errors fail
  closed. (#1050, #1051)
- **Stage-named progress notifications.** Added `progress_stage`, awaited `"starting"` and `"complete"`
  in `_safe_tool`'s async wrapper so short renders flush before returning, and passed optional stage labels
  (`palettegen`, `normalize`, `filtergraph`, `encode`, `render`, `complete`) through `StagedProgress`,
  `engine_merge._stage`, and `shorts_flow._StagedProgress` while preserving 1-arg and 2-arg callbacks.
  (#1050, #1051)
- **MCP 2.x async task lifecycle.** Added `kinocut/server_tasks.py` (`_TaskMiddleware` + bounded
  in-memory `_TaskStore`) advertising `capabilities.tasks` (`list`, `cancel`, `requests.tools.call`) and
  serving task-augmented `tools/call`, `tasks/get`, `tasks/list`, `tasks/result`, and `tasks/cancel` with
  `io.modelcontextprotocol/related-task` metadata, 2-space indented JSON text matching `_ResultText`, and
  static `INVALID_PARAMS` errors. OpenTelemetry server middleware remains stripped. (#1050, #1051)

### Fixed

- **`video_edit` timeline JSON hardening.** Restricted file loading to `.json` paths validated via
  `_validate_input_path`, capped reads at `2 MiB`, and returned sanitized errors via `_error_result(exc)`
  and `exception_kind(exc)`. (#1044, #1048)
- **Atomic waveform output, transition dimension preflight, and `@work/` defaults.** Made
  `kino audio-waveform -o` write atomically, preflighted matching dimensions in `glitch`, `pixelate`, and
  `morph` transitions (`resolution_mismatch`), and defaulted extensionless `@work/` intermediates to `.mp4`
  in `kinocut/workflow/paths.py` while keeping `render_dag` specs valid. (#1048)
- **Malformed-input guards, `StopIteration` safety, and public error hygiene.** Raised typed
  `MCPVideoError` with `exception_kind(exc)` and static prose across `creation_engine.py`, `otio_io.py`,
  `te/init_project.py`, `server_tools_sound.py`, `intent/caption_translate.py`, and
  `product/shorts_plan.py`, and raised `_unmeasurable()` instead of `StopIteration` in
  `frame_slots._head_decode_packets`. (#1048)
- **Docs, Linux xdist flake fix, and CI/Pages guardrails.** Updated `packaging/omarchy/README.md`,
  `ROADMAP.md`, and the directory status ledger; added fresh-file retries to
  `tests/test_linux_inode_reuse.py`; gated GitHub Pages deploy on public-claims verification; and added
  proxy reporting for path-filtered required checks. (#1042, #1046, #1048)

## 2.5.2 - 2026-12-29

Kinocut 2.5.2 closes the post-2.5.1 regressions and release-pipeline gaps surfaced during the 2.5.1 audit.
Frame cuts now survive rotated MP4 Display Matrix side data, coarse time-base upsampling, and non-zero stream
origins; core installs stay free of `numpy`, `Pillow`, and `PyYAML` import crashes; release builds ship
`py.typed` markers and fail closed on stale version pins inside built wheels and sdists; and CI/publish gates
verify real shard verdicts, both lockfiles, and clean linked-worktree pushes.

Full release notes: [2.5.2 release notes](docs/status/2026-12-29-2.5.2-release-notes.md).

### Agent-facing release summary

- **What agents can do now:** Run Kinocut from a zero-extra core install without `numpy`, `Pillow`, or
  `PyYAML` import failures (optional mask/YAML paths return typed `missing_dependency` errors with pinned
  install hints), read `fps` and `codec` directly on `convert` `EditResult` payloads, rely on
  `final_export_path` not doubling `-final` into `-final-final.mp4`, and invoke `video_init_project` safely
  even after `mcp_video.te.init_project` has been imported.
- **What got safer:** `frame_slots` reads decoded frames as JSON with `FFPROBE_EXACT_TIMEOUT`, propagates
  missing-`ffprobe` and process-ownership/cleanup errors, fixes dual-unit origin math in both
  `_window_listing` and `_decoded_window`, and caches `_decoded_clock_origin` across windows. `frame_cut`
  prevents coarse-time-base `trim=end` rounding loss (`24->60 [[0,1]]`, `10->30 [[0,4]]`, `25->60 [[0,5]]`),
  reduces `fps_num/fps_den` by GCD, guards `"N/A"` `nb_read_frames`, and requires `frames == measured.slots`.
  Merge rejects non-finite stream floats, applies `_GAP_REPAIR` without duplicate `aresample`, and widens
  bounded audio-end probing to `max(2 * tolerance, 1.0)`. Body swap scopes `pass_fds` to `/dev/fd/` and
  `/proc/self/fd/` paths and preserves primary render errors over workspace cleanup `OSError`. Snapshot
  copies close descriptors on `BaseException` and stay writable under denying Windows `umask`. Built
  artifacts include `py.typed` and fail CI on stale version pins; `merged_tree_tested.py` and
  `require_ci_verdict.py` require real test shards; and `security.yml` audits both `uv.lock` and
  `packaging/claude-plugin/uv.lock`.
- **Compat note:** MCP tool count stays **210** (`all`) / **18** (default) and CLI command count stays
  **180**. `EditResult` adds optional `fps` and `codec` fields (`None` when unset). `kino --mcp` prints the
  `mcp>=2.3,<3` upgrade hint only when an installed `mcp` version falls outside that range. Compatibility
  shim `mcp-video` advances to `1.6.30` pinning `kinocut==2.5.2`.

### Changed

- **Post-2.5.1 cutover, steering docs, and release guardrails.** Finished the `2.5.1` post-publish pin sweep
  (#1038, #1040), added `AGENTS.md` and `CODING_STANDARDS.md`, streamlined `docs/RELEASE_RITUAL.md`, shipped
  `kinocut/py.typed` and `kinocut_sound/py.typed`, hardened `.github/scripts/check-built-artifacts.py`,
  `merged_tree_tested.py`, `require_ci_verdict.py`, `check_release_docs.py`, `verify_red_green.py`,
  `ci.yml` (`ruff==0.15.13`), `publish.yml`, `catalog-pins.yml`, `claims-live.yml`, `pages.yml`, and
  `security.yml` (auditing both lockfiles), and updated `docs/status` competitive landscape notes (#1037,
  #1039).

### Fixed

- **Frame-slot JSON frame reads, fatal-error propagation, and dual-unit origin fix.** Switched
  `frame_slots._frame_stamps` from CSV to JSON with `FFPROBE_EXACT_TIMEOUT` for Display-Matrix rotated MP4s,
  re-raised `FFprobeNotFoundError` and process-ownership/cleanup errors, scaled `origin` consistently in
  `_window_listing` and `_decoded_window`, and cached `_decoded_clock_origin` across windows. (#1041)
- **Coarse-time-base `frame_cut` upsampling and exactness check.** Computed `trim=end` from the smallest
  stream tick strictly past the last kept slot, reduced `fps_num/fps_den` by GCD in `_restamp_clock`, caught
  `MCPVideoError` in decoded-duration probes, handled `"N/A"` `nb_read_frames`, and tightened
  `_assert_frame_cut_output` to require `frames == measured.slots`. (#1041)
- **Merge clock filtering, timeline fallback, negative silence, and corrupt-frame parsing.** Rejected
  non-finite floats in `_stream_float`, used `_GAP_REPAIR` once instead of duplicating `aresample`, widened
  `_first_audio_leaves_the_picture_end` probe span to `max(2 * tolerance, 1.0)`, fell back to container
  duration in `_picture_extent` on `invalid_media_duration`, matched negative `silence_start`/`silence_end`,
  and stripped nested `[component @ 0x...]` prefixes before corrupt-frame checks. (#1041)
- **Zero-extra dependency safety and PCM16 overlay type guard.** Made `numpy` lazy in
  `kinocut_sound/post/_fixtures.py`, raised typed `missing_dependency` errors (with pinned install hint for
  Pillow) in `engine_advanced_mask._generate_shape_mask` and `Cutfile.to_yaml`, and raised `TypeError` for
  float clips overlaid onto PCM16 arrays. (#1041)
- **MCP 2.x startup honesty and result metadata preservation.** Failed closed when
  `mcp._lowlevel_server.middleware` is missing, preserved `annotations` and `_meta` in `_ResultText`, and
  emitted the `mcp>=2.3,<3` upgrade hint only when an installed `mcp` version is incompatible. (#1041)
- **Convert metadata, review-card export naming, body-swap cleanup, and snapshot safety.** Populated
  optional `fps`/`codec` on `EditResult` in `_convert_result`, avoided doubling `-final` into `-final-final.mp4`,
  scoped `pass_fds` to `/dev/fd/` and `/proc/self/fd/` paths, preserved primary render errors when
  `TemporaryDirectory` cleanup fails, closed Linux sealed snapshots on `BaseException`, and bypassed Windows
  `umask` readonly bits via `_set_snapshot_mode`. (#1041, folding #1022)
- **Omarchy portability, wording polish, and Companion theme refresh.** Guarded `os.fchmod`, caught
  `(OSError, RuntimeError)` on `Path.resolve()`, called `refresh_live_theme()` after Companion `theme`
  updates, and named the exact unwritten piece in mid-install Omarchy refusals. (#1041, folding #1021)
- **Package shadowing and linked-worktree pre-push safety.** Imported `init_project` directly from
  `kinocut.te.init_project` in `server_tools_intent.py` and `cli/handlers_intent.py`, and stripped `GIT_*`
  environment variables in `tests/test_changelog_collision.py` and `.githooks/pre-push` step 4 so pushes
  from linked worktrees cannot re-initialize `.git/config`. (#1041)
- **Release-workflow shift-left and preflight tooling.** Fixed `tests/test_merge_probe_failure_keeps_audio.py`
  to avoid `sys._getframe(1)`, updated `install-omarchy.sh` for SIGPIPE-safe `--help` and `kino` shebang
  Python selection, and added `tests/test_omarchy_install_preflight.py` coverage. (#1033, #1038, #1039, #1041)

## 2.5.1 - 2026-12-29

Kinocut hooks into Omarchy with one command, `kino theme omarchy --install`: a theme hook, a launcher
entry, the packaged skill and a theme that follows the desktop, with open review pages following a theme
switch live, a desktop notice when a long command finishes, and an Omarchy-aware `kino doctor`. Its MCP
server runs on mcp 2.x, the version Arch ships, so `kino --mcp` starts on an Arch system Python.

The fixes below came out of auditing the release candidate against real files and against the published
2.5.0, and out of running the whole test suite on FFmpeg 6, 7 and 8. The frame-indexed cut keeps every
frame it names: its last frame on FFmpeg 7.1, single-frame ranges, a variable-rate file's frames in their
own slots, a file whose frames carry no duration, and a stream-copied trim that opens on preroll. A track
that starts after its video keeps its delay. A failed or interrupted render leaves nothing at the output
path. A merge joins the streams its clock was measured from. `video_body_swap` takes standalone audio
mixes. The Omarchy install, removal and theme commands refuse a folder or a file they cannot use before
writing anything, on the dry run and on the real run alike, and never replace or remove a file that is
not Kinocut's.

What each fix changed, with its evidence: [2.5.1 release notes](docs/status/2026-12-27-2.5.1-release-notes.md).

### Agent-facing release summary

- **What agents can do now:** Run `kino theme omarchy --install` on Omarchy to hook Kinocut into the
  desktop (theme follow, hook, launcher entry, skill link; `--remove` takes it out again and puts the
  previous theme back), open the Edit Bay on a clip with `kino review-ui --open` (or `--latest-recording`),
  and read the Video Receipt that `video_export` returns by default, now with up to four stills, an `Audio`
  fact (measured loudness and true peak, for a cut up to 15 minutes long) and **Recheck audio** / **Adjust
  grade** actions.
- **What got safer:** A failed or interrupted render leaves nothing at the output path, for every effect, layout,
  text, mograph, glitch, transition and object-matte writer, and a `video_body_swap` that fails or is refused leaves
  an existing file as it was, a file that appears at the output path while it renders included. Body swap accepts a
  standalone mix (WAV, MP3, FLAC, OGG, Opus, M4A, ADTS) and a 5.1 FLAC, reads the approved audio before the render and
  compares each stream's configuration, codec private data included. A frame-indexed cut keeps every frame,
  single-frame ranges included and a variable-rate file's frames in the slots they belong to, its last frame included
  where the file stores no frame duration, on a clock coarser than the cut's own and in a program stream alike. It
  measures the whole keep before it renders anything, so two pictures in one slot refuse up front and a keep with no
  picture to keep says so (`frame_cut_nothing_kept`); and a keep that opens on a hole shows its first picture from the
  keep's first slot, with its sound. It reads each range's sound on its audio track's own clock, counted in samples,
  and a track that starts after its video keeps its silence in front of the sound, in a frame-indexed cut, in the
  time-based silence cut and in a merge. A cut reads a track from where it really starts and measures the picture from
  the frames a file presents; a merge joins the streams its clock was measured from, keeps its sound when the probe
  before its join fails, and joins a clip at the length of its picture. Opening a review removes only a link Kinocut
  made and still holds the receipt for: the link is made under a private name, read back there, moved into place only
  while it is still the link Kinocut made, and receipted only while it still stands there, so a rival that takes
  either name is refused and left standing, on a failure too. A snapshot copy removes only the object it created and
  closes each of its descriptors once. A timestamp step of 10 ms or more in a track stays where it is, as silence. A
  body swap whose workspace cannot be cleaned up leaves the output as it was. Every piece `kino theme omarchy
  --install` writes is created without replacing anything, or replaced only while it is still Kinocut's own, judged
  right before the rename by device, inode, file type and change time; an install with a folder it cannot use refuses
  before it writes anything, and `--install --dry-run` shows the live entry the real install writes. `--remove` leaves
  a file that is not Kinocut's in place; `--sync` is held inside the home like the install, and the dry runs write
  nothing and report only what the real runs would refuse. Rescue receipts hash the input before the repair runs. A
  release is published only from a commit whose newest CI run passed, while its tag still names the audited commit on
  the remote, both checked again right before each upload, and a failed change check in CI runs every lane instead of
  skipping it. `video_inspect_temporal` reads both of FFmpeg 9's corrupt-frame diagnostics and keeps one it cannot
  place.
- **Compatibility note:** The server needs `mcp>=2.3,<3`. Tool listings match 2.5.0's except for `video_export`'s new
  `review` field, and a result's text and a refusal's text read as they did. Two SDK answers differ: an unknown method
  is refused as "method not found" instead of "invalid parameters", and a crashed tool reports `Error executing tool
  <name>` without the crash text. `pydantic-settings` is no longer a dependency. On FFmpeg 7.1 a frame-indexed
  `silence_cut` and the workflow's `frame_cut` step keep their last frame; with audio the render is two passes. A
  frame-indexed cut pads audio that ends before its video with silence, and refuses a sparse source whose compacted
  frames would overlap, where 2.5.0 wrote the cut one frame short. Frame 0 is the first frame whatever its timestamp;
  2.5.0 read frame indices from the file's clock and could keep the wrong frames without a word. A source that puts
  two frames in one slot of the cut's rate is refused (`frame_cut_slot_collision`) instead of written with one of them
  lost and the other repeated. The time-based silence cut ends where its picture ends; sound that outlasted the
  picture used to run on. The time-based silence cut writes a variable-rate source at its base rate when the output is
  a MOV-family container, and a merge's restamp render does the same. A frame-indexed cut of a file none of whose
  packet times can be read refuses (`frame_cut_slots_unmeasured`), and so does a keep that cannot be measured once its
  windows are read in parts and the ones holding a picture with no time are decoded; before, such a keep passed an
  exact cut and refused a short one. A keep that names no picture the source holds refuses as
  `frame_cut_nothing_kept`, where before it failed inside FFmpeg. A source that puts two frames in one slot of the
  cut's rate is refused wherever in the file the two lie, behind a reorder of sixteen B-frames at one frame per second
  and in a program stream whose pictures carry no time included, and the same recording gets the same verdict whatever
  its start offset. A clip whose sound does not start with its picture or end with it, or whose container outlasts its
  picture, with or without audio, is normalized by a merge instead of copied.

### Changed

- `B` switches to the next bay (`01 Calcite` → `02 Edit Bay` → `03 Safelight`) on the review pages, the
  audio audition deck, the Chrome companion and the Hermes Desktop Studio pane (while that pane has
  focus). The Bay Inspector moved to `Shift+B`; its header switcher still opens it, and its cards
  still pick a bay directly.
- `packaging/omarchy/install-omarchy.sh` now runs `kino theme omarchy --install` (and passes `--dry-run`
  through) instead of only switching the theme to follow Omarchy.
- The audio audition deck builds its page script through the same path as the review page, so it
  follows the live theme as well.
- `kino review-ui` takes its output directory as optional; without one it uses Kinocut's own review folder.
- Kinocut's MCP server runs on mcp 2.x (`mcp>=2.3,<3`), the major version Arch ships, so `kino --mcp` starts on
  an Arch system Python with the SDK Arch ships (measured on mcp 2.3.0 and 2.4.1 from PyPI, not on an Arch
  machine), and the AUR recipe's handshake check (`packaging/aur/PKGBUILD`) passes from this
  release on; the recipe is repinned to 2.5.1 once PyPI serves it. The
  move changed nothing a client reads: on all six tool surfaces (default, all, `profile:editor`; plain
  and compact schemas) the `tools/list` payload is identical to what the 1.x server sent from the same
  tree, and so is the text of a result, a tool's result indented and a refusal Kinocut writes on one
  line. From mcp 2.4.1 on the SDK writes the first on one line, so Kinocut indents it itself, on every
  2.x minor. Against the published 2.5.0 the listing differs in one field only, `video_export`'s new
  `review`. Two answers come from the SDK and did change:
  a call to a method it does not know is refused as "method not found" instead of "invalid parameters",
  and when a tool crashes the client is told `Error executing tool <name>` without the crash's own text.
  The handshake names the server `Kinocut` (the title clients show in their server lists) and no longer
  advertises an empty `experimental` capability. `pydantic-settings` is no longer a dependency, and
  `httpx` is named where Kinocut imports it (the `image-ai` extra) instead of arriving by way of the old
  SDK. The SDK wraps every request in an OpenTelemetry span by default; Kinocut removes that
  middleware, so the server still starts no telemetry span.

### Added

- A Video Receipt card carries up to four stills beside the inline player, an `Audio` fact with the measured
  integrated loudness and true peak (`none` or `silent` when that is what the file holds; a cut longer than
  15 minutes carries no loudness fact), and two more actions: **Recheck audio** and **Adjust grade**.
- `video_export` returns a Video Receipt for the finished export by default (`review=False` skips it),
  as `video_trim`, `video_merge` and `video_shorts` already did.
- **Kinocut hooks into Omarchy with one command.** `kino theme omarchy --install` puts a script where
  Omarchy runs it after every theme switch, adds a *Kinocut Studio* launcher entry with its icon, links
  the packaged `kinocut` skill into every agent skill directory Omarchy links its own skills into, and
  switches the theme to follow Omarchy. `--remove` takes every piece out again. A file that is not
  Kinocut's is not replaced or removed (a skill link that leads to the packaged skill counts as
  Kinocut's, so `--remove` takes it out), each piece can be left out (`--no-hook`, `--no-launcher`,
  `--no-skill`, `--no-follow`), `--dry-run` prints what would be written, and off Omarchy it refuses.
- **Open pages follow the desktop theme live.** While the theme follows Omarchy, a review page or
  audition deck opened from disk picks up a theme switch within about 1.5 seconds, without being
  rebuilt. A bay picked on the page itself stays until the theme really changes.
- `kino review-ui --open [--media PATH | --latest-recording]` opens the Edit Bay on a clip, which is
  what the launcher entry calls. The clip is linked beside the page, never copied. `--latest-recording`
  takes the newest Omarchy screen recording.
- A CLI command that runs for 10 seconds or longer posts a desktop notice when it finishes, through
  Omarchy's notifier or `notify-send`. Lookups and viewers stay quiet (`doctor`, `info`, `theme`,
  `review-ui`, `edit-session`), so does the MCP server, a notice that cannot be delivered is dropped
  without failing the command, and `KINOCUT_NOTIFY=0` turns notices off.
- On Omarchy, `kino doctor` reports the Omarchy version, the active theme and the bay it maps to, and
  the state of the follow, hook, launcher, skill and notifier. Its VA-API row tries each render node with
  one real frame until one encodes, instead of trusting FFmpeg's encoder list, so a machine that lists `h264_vaapi`
  without a usable encoder is told so.
- `kino theme omarchy` reports the integration state next to the theme mapping, and `--sync` writes the
  live theme file; `kino theme set`, `mode` and `solid` keep that file current.
- The `kinocut` skill ships inside the wheel (`kinocut/skills/kinocut`), so an installed Kinocut has a
  skill to link.

### Fixed

- A frame-indexed cut of a file read by its decode clock, with B-pictures (H.264 in ASF), mis-measured a keep
  whose packets are read from a seek. The second packet of a seeked ASF read carries no time, so the window
  was measured by decoding; the decoder hands pictures over on their presentation times, which begin a
  reorder after the decode clock does, and those were read against the decode clock's origin. Every picture
  of the window landed two slots late: the second slot at half the rate was written with one of its two
  pictures, a single frame inside the file kept nothing (`frame_cut_nothing_kept`), and a keep reaching
  past the file's end was refused `frame_cut_output_mismatch`. 2.5.0 wrote wrong pictures there. Such a
  window is read against the time of the first picture the decoder outputs now, the clock the render
  starts on.
- A frame-indexed cut of an AVI written with B-pictures (`mpeg4`, `mpeg2video`) measured every slot one
  picture late. The file stamps its reference pictures with decode times only, and the cut took its
  origin from the first B-picture that carries a presentation time: a cut of the whole file answered
  one frame short, a keep of its last three pictures kept two, and a half-rate cut of the first slot
  refused a collision the file does not have. 2.5.0 mis-cut the file as well.
- A frame-indexed cut of a stream-copied trim of an open-GOP MPEG-2 program or transport stream
  refused a keep of the trim that reached past its end. The trim opens on two B-pictures that present
  before its first keyframe and cannot decode; the decoder drops them and the render's clock starts at
  the keyframe, but the cut took its origin from them, two pictures early. A keep reaching past the
  end refused `frame_cut_output_mismatch`; in the program stream a one-frame keep at the start refused
  `frame_cut_nothing_kept`, and the second slot at half the rate, which holds two pictures, was
  written with one of them. 2.5.0 cut the first two of these right on FFmpeg 9.1 and 6.1.1, and wrote
  no picture, or one short, on 7.1.6. Where a file's head opens on a picture with no time beside
  stamped ones, or on a picture presenting before the keyframe that proves it, the origin is the time
  of the first picture the decoder outputs now, and a listed packet that presents before it is a
  picture the decoder dropped and is counted nowhere.
- A frame-indexed cut of a source whose clock is coarser than the cut's frame period kept the wrong
  picture: a 25 fps AVI cut at 29.97 fps repeated the picture before an empty slot over the picture
  after it and dropped the last kept frame. The cut now stamps its frames in a clock that holds its
  frame period exactly; the same pictures in a Matroska were already cut right, and so did 2.5.0 the AVI.
- A keep that opens on slots where a variable-rate source holds no picture (a screen recording where
  nothing changed) showed its first picture while the sound of those slots was still to come, as many
  frames late as the hole is long, on FFmpeg 7.1 and 9.1. The render's clock now starts at the keep's
  first slot: the first picture fills the hole and its sound meets it, and a keep is cut to its
  own length wherever the source covers it, empty slots included.
- A frame-indexed cut could not check for two pictures in one slot wherever a window's read was outrun
  by the file's reorder or by the keep's length. At 1 fps with sixteen B-frames two pictures sharing a
  slot were cut with one of them dropped, to an exact frame count; a keep of 555,000 packets exceeded
  the command's output limit and passed unmeasured, with nothing left to look for a collision. A
  window is read by packet count now and stands for the window once the file ends inside the read or
  thirty-two pictures past the window's end are listed; a window too long for one read is read as two.
  A source that still cannot be measured refuses the cut, an exact frame count included.
- An MPEG-2 program stream stamps the first picture that starts in each packet and none that starts
  inside a packet written for another, so at DVD sizes a few pictures in a hundred carry no
  presentation time. A window holding one passed unmeasured: at 12 fps of a stream that stamps one
  picture in three, every slot held two and the cut came back the right length as slow motion. Such a
  window is measured by decoding it now, as its decoder places each picture, and the collision is refused.
  The last picture of such a file is one the decoder still holds when the file ends and hands over
  with no time; the render gives it the time of the picture before plus that picture's duration, and
  the cut measures it the same way, so a keep that reaches the file's end keeps it.
- A keep that ran past the end of a file whose frames carry no duration (a Matroska file written
  without frame durations, where the last gap is a screen recording's last still stretch) answered
  with a frame or more past the source's last picture and was refused as an exactness mismatch. The
  output now ends at the last picture the source holds inside the keep.
- Two pictures in one slot, and a keep the source holds no picture in, refuse before anything is
  rendered. The empty keep answered "FFmpeg processing failed" with nothing about why; it now says
  the source holds no picture in the kept ranges (`frame_cut_nothing_kept`).
- The frame-indexed cut's bounded packet read was blind at its edges. FFprobe stops a window's read at the first
  packet, in decode order, whose time reaches the window's end, so a B-frame presented inside a kept range but decoded
  after that packet was never listed: two 30 fps frames cut to frames 0 and 1 at 15 fps were accepted where the
  whole-file read refused them, and the count check could not see the frame it lost. A MOV with preroll listed nothing
  and passed, a raw elementary stream with no timestamp on any packet passed as unmeasured, an MPEG-TS packet's side
  data was read as its flags, and the same recording shifted by two seconds got a different verdict, because the slot
  arithmetic ran on floats. Every window now reads past the last slot it judges, by packet count until the file ends
  inside the read or thirty-two shown pictures have passed it, a listing is accepted only when it proves the read
  began at or before the window's start, slots are counted in whole stream ticks, the flags come from their own field,
  and a source with no timestamp anywhere refuses. A variable-rate source with a hole inside the keep came out one
  frame long, at EOF; the render now ends at the length of the slots the keep names. A sixth audit read that result
  against the render. Two kept ranges inside one group of pictures were refused on a collision that is not there: the
  second window's seek lands back at the earlier keyframe and lists the first window's packets again. `pts_time`
  prints six decimals, so a 30 fps frame at 1/30 s fell a third of a microsecond short of the 15 fps boundary it lies
  on: the measurement missed the collision and the cut dropped a frame in silence. An AVI, whose packets carry `dts`
  only, and a stream-copied trim with more than 512 discard-marked preroll packets refused as unreadable, where 2.5.0
  cut both. A packet two windows list is counted once now, stamps are whole stream ticks counted by one expression in
  the probe and in the render, the decode clock stands in for the presentation clock only when no packet in the
  listing presents, and a first read that holds nothing but preroll is followed by a longer one. A transport stream
  seeks by decode time and lands inside a group of pictures, whatever the picture, so its window listing began one to
  three frames short and was trusted by where its first packet presented: at half the source's rate an H.264, HEVC or
  MPEG-2 transport stream passed every slot that holds two frames with one dropped in silence, and at its own rate
  counted ten frames as nine. A listing is trusted by a keyframe at or before the window now, or by a read from the
  file's start, and one that shows neither is read again from further back.
- A verified source copy could still be rewritten by name while Kinocut held it. On macOS the copy
  kept its name and stayed writable until after it was filled, so a process that opened the name
  during the copy rewrote the bytes after the verification; a real `kino audio-bed` render on a
  417 MB source failed that way. And a permission change sat between the identity check and the
  removal, so a rival file that took the name at that moment was deleted while the copy reported
  success. The copy is read-only from the instant it exists on every POSIX host, and on macOS it
  loses its name before its first byte. A source descriptor that leaked when the handover failed is
  closed.
- A different link to the same file could still take a link's name before the receipt. The receipt
  was taken by looking at the public name right after the link was made there, so a rival moved in
  at that moment read back as Kinocut's and was deleted by the next clearing. The link is made and
  inspected under a private staging name and moved onto the public one with the exclusive rename; a
  name taken in the meantime is refused (`media_name_taken`, `skill_link_taken`) and left standing.
  And a bay reached through a symlinked folder has two names: a link Kinocut made under one was not
  known under the other, so its own clearing left it and the next opening refused it. The receipt is
  written and read under both spellings.
- Four pieces of the Omarchy install were still written by a plain replace. A file planted between
  the preflight and the write replaced the launcher entry, the icon, the previous-theme record or
  the live theme script; each is created without replacing anything, or replaced only while it is
  still Kinocut's own (`entry_name_taken`, `icon_name_taken`, `follow_was_not_ours`,
  `live_theme_name_taken`). An icon with a namespaced marker, or the marker inside another
  attribute's value, was judged Kinocut's and removed; the root tag's attributes are read now and
  the exact pair must stand as its own. `--sync` wrote through a default data directory that leaves
  the home, where the install refuses; it refuses the same way (`path_escapes_home`). A dry
  `--sync` said "Would write live theme" where the real run refuses, and a dry install with no
  `kino` on PATH said nothing; both say now what the real run would do, and a dry install names the
  live theme write. A sixth audit found a dry install whose package carries no skill promising an
  install the real run stopped halfway through, hook and launcher written; both refuse before any
  write now, and a dry run with conflicts prints its refusals and nothing else.
- A video-only clip whose subtitles ran past its picture joined to twice its length. The container
  check came after the return a clip without audio took, so two copies of a 2 s picture with 4 s of
  subtitles merged to 6.0 s with a two-second hole; the container is judged first now. And a healthy
  clip was needlessly re-encoded: a matched PCM track in tenth-second Matroska blocks was read as
  sound that stops early, because the bounded read judged each packet by its start. It judges each
  packet's end now, so the pair is stream-copied (25 fps and 48 kHz PCM, 4.000 s) where it came out
  30 fps AAC at 4.05 to 4.09 s.
- The image's second tag went out behind the first upload's checks. Both tags were pushed from one
  loop after one pair of guards, so a release tag that moved, or a CI verdict that changed, during
  the first upload still let `latest` through. Each tag is its own upload step now, each preceded by
  both guards, and the rehearsal runs the same two steps.
- A merge could come out with no sound, or at the wrong length. When the probe before its join
  failed, the explicit stream maps added earlier in this release treated the clips as video-only,
  so one failed probe wrote a video-only file where 2.5.0 kept the audio. An unknown audio topology
  leaves the stream choice to FFmpeg again. The same join advanced each clip by its container's
  duration, so two copies of a clip with 2 s of picture, 2 s of first audio and 4 s of second
  audio merged to 6.0 s, a Matroska clip whose tracks report no duration merged to 5.0 s, and one
  with 1 s of audio came out as 4.0 s of picture beside 2.0 s of sound. A clip whose container
  outlasts its picture is normalized like any other now, and a track that reports no duration is
  measured by one bounded read around the picture's end; all three merge to 4.000 s of picture, with
  sound to 4.02 to 4.06 s (the last AAC frames).
- A gap shorter than a tenth of a second moved every later sound earlier. `aresample` closes a
  timestamp jump below its default hard-compensation threshold, so a 64 ms hole at 0.43 s came out
  of both cut engines with the following sound 64 ms early and the silence at the end of the track.
  The gap repair sets its threshold at 10 ms, above real timestamp jitter: any timestamp step of
  10 ms or more stands as silence where it is, and a continuous track is unchanged sample for
  sample. A single packet stamped 10 ms or more late, in a track that loses no samples, is read
  as such a step: as many samples as it is late are muted there. 2.5.0 played it on.
- A frame-indexed cut of an ordinary long recording was refused. The packet listing the cut reads grew with the file:
  18.2 MB in one command for 58 minutes at 60 fps, past the limit on a command's output, where 2.5.0 cut the same five
  frames. The read is bounded now: one small listing of the file's first 512 packets finds where the clock starts, and
  one more per kept window reads that window by packet count (a window too long for one read is read as two). A
  picture packet with no timestamp was also dropped from the count in silence, so a source was reported measured when
  it was not. A window that holds a picture without a time is measured by decoding it now, and a keep that still
  cannot be measured refuses the cut, an exact one included; only a file with no readable timestamp at all refuses
  outright.
- A snapshot copy could still delete a file that was not Kinocut's. On macOS the handover unlinked
  the destination, hashed the held copy, then unlinked the destination a second time: a file
  created at that name during the hashing, which takes seconds on a large source, was deleted and
  the copy reported success. On a copy that fails midway, the Linux and Windows branches removed
  the partial file by name. Anything standing at the destination after the hashing is left alone
  now and the copy fails with `source_identity_changed`; every removal of a named path is bound to
  the object the run created (device, inode and file type) on macOS, Linux and Windows alike, at
  success, on a failed copy and on an exception.
- A link Kinocut made was receipted by a second look at its name. The review bay's `media.<ext>`
  link and the Omarchy installer's skill links were created and then recorded from whatever stood
  at the name a moment later, so a rival that took the name in between was receipted as Kinocut's
  and deleted by the next clearing or removal. A link is receipted now by the identity taken when
  it was made; a rival in that window is refused (`media_name_taken`, `skill_link_taken`), left
  standing, and never removed. The name-based receipt is deleted.
- The Omarchy installer still had nine ways to overwrite, remove or misreport a piece it had not
  made. An install overwrote an empty, unreadable or foreign previous-theme record, and with
  `~/.mcp-video` a symlink out of the home it wrote three files outside the home; both are
  preflighted on install and removal (`follow_was_not_ours`, `path_escapes_home`). An icon whose
  root tag carried `other-data-kinocut-installed="true"` was removed; the marker must be a whole
  attribute. A hook planted after the identity check was overwritten; a name that was free is
  created exclusively. A skill link swapped in after the ownership judgement was removed; its
  identity is captured before the judgement. `--sync --dry-run` created the live file; it writes
  nothing and says what it would write. An icon-only removal read "Would remove: nothing"; the
  icon is named. `kino theme set` saved the bay and then said "nothing was changed"; the
  live-theme file is checked first. A review or audition page was handed any file standing at the
  live-theme path; it is handed one only when Kinocut can prove the file is its own.
- A `video_body_swap` called from inside a caller's `except` block could publish after a failed
  cleanup. The cleanup check read the interpreter's current exception, which inside a handler is
  the caller's, so a cleanup failure after a successful render was swallowed and the staged render
  went out. The refusal depends on the render's own outcome now, whatever the caller is handling.
- The publication guards could go stale before an upload. Both image jobs ran the whole
  multi-architecture build after their checks, both npm jobs asked the registry after theirs, and
  the registry job published twice on one pair of checks with two logins between. The image is
  built into an archive first and pushed with `skopeo` only after both guards are re-read, npm
  asks the registry before the guards, and the registry job runs both guards before each of its
  two publications. A rehearsal workflow runs the image path against a registry on the runner on
  every pull request that changes it; it pushed the multi-architecture image with its provenance
  under both tags in about five seconds.
- The stream clock every cut reads was wrong at its edges. A stream whose start the probe does
  not report counted as starting at zero, so a track 0.3 s late was read 0.3 s early. Fifty
  adjacent one-frame ranges of a 29.97 fps source whose track runs 0.303 s late decoded 18,311
  of 73,573 samples differently from the one span they cover; every window is now cut at rounded
  sample indexes from one origin, so adjacent ranges tile the source exactly. A track with an
  internal gap (samples missing between 0.4 and 0.9 s) came out of both cut engines with the
  later sound 0.5 s earlier; the render now keeps such a gap as silence on the track's own
  clock, and a continuous track passes through unchanged. And a MOV whose first packets are
  discard-marked preroll at negative timestamps measured 2.0 s of picture for the 1.8 s it
  presents; the extent now counts presented frames only, so the sound ends with the picture.
- On FFmpeg 7.1 the time-based silence cut lost its last frame (24 of 25), as the frame-indexed
  cut did before the first audit: after `setpts` that line hands the muxer frames with no
  duration, and the MP4 muxer drops the final packet. A cut written to a MOV-family container
  now ends its video chain at the source's base rate, which is the identity for a constant-rate
  source.
- A frame-indexed cut could lose a frame without a word. A source whose advertised rates look
  constant skipped the packet-time probe, and equal rates do not establish even spacing: a 25
  fps Matroska whose frames sit at 0, 16 and 80 ms put frames 0 and 1 in one slot, and the
  ten-frame cut rendered frame 1 twice. Every source's packet times are read now (the whole file at
  first, 0.082 s on a ten-minute file; since the bounded read, the file's first packets and the kept
  ranges' windows only); two frames in one slot refuse the cut, and times that cannot be read refuse
  it too (`frame_cut_slots_unmeasured`). The same probe read every video track, so a file with
  two was refused for a collision that was the second track's packets; it reads the stream the
  render maps now, and skips the packets a file marks as discard.
- Four frame cuts that were honest were refused for durations they do not have: three 29.97 fps
  frames into Matroska (0.146 s of video reported for frames ending at 0.100 s), the same into
  AVI, and cuts from an MPEG-TS into AVI, where an AAC render's priming and trailing pad are
  counted as sound because the container carries no trim metadata. A reported video duration
  that disagrees with the decoded frames is remeasured from them, and the audio tolerance
  carries one AAC frame of priming and one of trailing pad.
- A merge of matching clips could join the wrong streams. Its concat commands named none, so
  FFmpeg picked an audio track by its channel count: a clip whose first track carries the
  dialogue and whose second is silence merged into silence where the dialogue is. Both renders
  now map the first video and audio streams, the ones their clock was measured from. A clip
  whose audio does not start with its picture or end with it is normalized like any other
  clip: one whose picture starts 1.0 s into a 3.0 s track, merged with itself, came out as 5.0
  s of video beside 6.02 s of audio. And the merge's restamp render lost its last frame on
  FFmpeg 7.1 (69 of 70); it ends at the clips' shared base rate now.
- A `video_body_swap` that rendered directly published the new file before it cleaned up its
  workspace, so a cleanup that failed raised after the output had been replaced. The workspace
  is gone before anything is published; a cleanup that fails now leaves the output as it was
  and refuses with `workspace_cleanup_failed`.
- `kino theme omarchy --remove` could delete files that were not Kinocut's: an icon passed as
  Kinocut's when its marker appeared anywhere in the SVG, even inside a comment, and the
  live-theme file and the previous-theme record were removed with no ownership check, while
  the dry run reported no conflict. Every piece is Kinocut's only by the exact mark its writer
  puts in it; what Kinocut cannot prove its own is kept and named, and the removal refuses
  while any stands. Writes and removals are bound to the object the plan or the check saw, so
  a link or file swapped in between is left alone, and `--sync` and `kino theme set` refuse to
  overwrite a live-theme file of someone else's. A previous-theme record written by an earlier
  build is still recognized by its shape, so its bay is put back.
- The publishing workflow checked the release tag's binding right after its checkout and then
  built for minutes. Every publishing job now re-reads the tag binding and the CI verdict
  immediately before its upload, and a test holds that order.
- `video_body_swap`, `video_audio_bed` and `video_salvage` copy the approved source into a private
  snapshot before they render. When a file already stood at the snapshot's path the copy failed as it
  should, and then deleted that file; when another file took the path in the middle of the copy, the
  same happened to it and its mode was changed. Both removals now require the file to be the very one
  the run created (the same device and inode): anything else is left alone and the copy fails with
  its usual error. The path is inside a private workspace, so this was hard to meet.
- Forgetting a review page, or clearing its media links, removed whatever stood at the path once the
  ownership check said Kinocut's, even a link of the user's put there between the inspection and the
  check; and opening the bay on a clip crashed with an untyped error when another file took the
  `media.<ext>` name before the link was made. A page or a link is now removed only while it is still
  the very object that was inspected (the same device, inode and type), and a name taken meanwhile
  refuses with the usual `media_name_taken` error, leaving what appeared in place.
- A frame-indexed cut written to MPEG-TS was refused as short: ffprobe only estimates an MPEG-TS
  stream's duration (0.747 s reported for 1.024 s of decoded audio), and the exactness check
  trusted the estimate. An audio duration that disagrees with the picture is now counted from the
  decoded samples before the cut is refused.
- A frame-indexed cut read a range's audio on the wrong clock in three more cases. Its audio pass
  reads the source's audio alone, and for MPEG-TS FFmpeg then starts that input at the audio
  stream's own start, so a range that did not begin at frame 0 read its sound from the wrong
  place: a burst that belongs 0.337 s into the cut began at 0.037 s. A range that opens with
  silence for a late track came out the wrong length (0.129 s for 0.2 s, and 0.257 s for 0.08 s
  when the range lay wholly before the track), which moved every later range and lost the end of
  the cut. And fifty one-frame ranges at 29.97 fps lost 23 samples to rounding each range on its
  own. Every range's audio is now read on the track's own clock and counted in samples, so
  consecutive ranges add up to the span they cover.
- The time-based silence cut measured the audio stream FFmpeg picks by default while it rendered
  the first one, so in a file with two audio tracks it could cut audible dialogue away. The
  silence cut and a merge that normalizes its clips now name the first video and audio streams,
  the ones their clock was measured from.
- A frame-indexed cut of a source whose time base is the frame period (an AVI) at 29.97 or 23.976
  fps lost the last kept frame. The trim that ends the selection wrote its endpoint with six
  decimals, which on that clock rounds just below the last kept frame, and the cut was refused as
  one frame short. The endpoint is now the first frame the cut does not name.
- The frame-indexed cut's exactness check refused honest cuts and passed a lossy one. An MPEG-TS
  source prints packet side data, which its packet reader could not parse, so a range reaching
  past the last frame was refused as unmeasured. A Matroska source stamps milliseconds, which at
  23.976 fps counted one slot too few. A cut written to Matroska was refused because ffprobe
  reports no stream duration there; it is now measured from the decoded frames. And a source
  that puts two frames in one slot of the cut's rate lost one of them while the count and the
  duration still matched; the cut now refuses and names the two frames.
- The time-based silence cut (`video_ai_remove_silence`) kept sound that ran on past the last frame.
  It took the length of its timeline from the container, which is as long as its longest stream, so
  one second of picture beside three seconds of sound came out with 3.0 s of audio. The timeline is
  now the picture's own length, measured the way the audio bed measures it, and the cut ends where
  its picture ends.
- `kino theme omarchy --install` and `--remove` judged a desktop entry Kinocut's when it merely
  mentioned `X-Kinocut-Installed` (so an entry reading `X-Kinocut-Installed=false` was replaced),
  and judged a skill link Kinocut's when its target merely ended in `/kinocut/skills/kinocut` (so a
  link into another checkout was replaced). Ownership now needs the exact line Kinocut writes, a
  regular file where Kinocut writes a regular file, and for a skill link either the packaged skill
  it resolves to or Kinocut's own record of making that link. A dry run and the real run share one
  plan, so a link that is kept is reported once, as kept.
- Opening a review could delete a link of the user's. `forget_page` judged `review.html` and
  `kinocut-fonts.css` by following a symlink, so a user's link that happened to point at a page
  Kinocut owned passed as Kinocut's and was unlinked. Both must now be regular files before their
  ownership is judged; a link is left alone.
- An audio audition page written to a directory someone named carried the home directory's
  live-theme `file://` URI. Like a review page, it now follows the live theme only in Kinocut's
  own review folder.
- `video_body_swap` called directly, without overwrite consent, overwrote a file that appeared at the
  output path while the render ran: the path was checked once, before the render, and replaced
  unconditionally after the proof. The direct path now publishes through the same anchored
  publication as the guarded path, which looks at the destination again when it publishes. A file
  that appeared is left as it is and the swap refuses as it does for any existing output.
- The time-based silence cut (`video_ai_remove_silence`, `video-ai-remove-silence` on the CLI) and a
  merge that normalizes its clips started an audio track's sound on the first video frame when the
  track began after it. The cut's sound ran early by the track's delay and every segment after a
  gap ran earlier still, and a clip's whole track was moved onto its opening when its video
  started after its audio. Each kept segment and each clip is now read from its first video
  frame, with the track's own silence in front of it and its audio made exactly as long as its
  picture. Measured on a track 0.3 s late: the sound began on the first frame before and begins
  0.3 s in now, in the cut and in a merge.
- A frame cut over ranges of single frames kept only half its frames. The concat filter gives a
  one-frame segment no clock advance, so every kept frame of singleton ranges landed on the same
  timestamp and the muxer silently dropped the collisions — four requested frames rendered as two
  (80 ms of video under a 160 ms audio track), on every FFmpeg version. The kept frames are now
  chosen on one timeline and lose only the gaps before them, so each keeps its own slot and a
  range that starts past the first frame still starts at zero. The stream is bounded where the
  last range ends and made constant-rate at the cut's rate: that stamps every frame's duration,
  which FFmpeg 7.1 needs to keep the last frame, and repeats a frame where a sparse source holds
  none. Each range's audio is made exactly as long as its frames: a track that ends early is
  padded with silence to the video's end, and one that starts after the first frame keeps its
  silence in front of the ranges it precedes, where the cut used to begin their sound early by
  the track's delay. Frame 0 is the first frame whatever its timestamp: a file whose video starts
  after its audio was cut from the file's clock, keeping the wrong frames while reporting success.
  The rendered cut is decoded back once and refused unless
  it holds every frame the source holds inside the ranges; a range reaching past the last frame
  and a shorter audio track are cut as they always were, and a sparse source whose compacted
  frames would overlap is refused instead of losing one without a word. The glitch effects'
  receipts carry the render's measured time again: the result was built before the timing context
  closed, so `elapsed_ms` came back `None`.
- Installing into Omarchy replaces or removes a piece only while it is still Kinocut's own, judged right
  before the rename. A desktop entry or launcher
  icon of someone else's under Kinocut's names is refused with a typed error that names the piece
  (Kinocut recognises its own pieces by the markers it writes into them, as the hook and the desktop
  entry already did), removal refuses and leaves such a file in place instead of unlinking any
  matching icon, a dangling skill link of someone else's is kept instead of being replaced, and a
  symlinked parent that would carry a write outside the home directory is refused. `--dry-run`
  reports exactly the conflicts the real run refuses.
- `kino theme omarchy --remove` puts the theme bay that preceded Omarchy back: the install records it
  beside `theme.json`. Without such a record (following was switched on outside `--install`), the
  removal says plainly that the theme still follows Omarchy instead of leaving it silently.
- The Kinocut Studio launcher entry calls `review-ui --open --media=%f`, with the field code riding on
  the flag: launching it with no file selected now opens the bay on its own instead of dying on a
  bare `--media` ("expected one argument").
- A review page written to a directory someone named no longer embeds the home directory's
  live-theme URI, so a page handed to someone else discloses no local path. The live-theme reference
  (the page that follows Omarchy's theme switches) exists only in the review bay Kinocut keeps on
  this machine.
- `packaging/omarchy/install-omarchy.sh` checks that the `kino` on PATH actually knows
  `kino theme omarchy --install` before running it (its own `--help` mentions the flag), and when it
  does not, fails naming the first Kinocut that has the flag (2.5.1) instead of passing an argument
  the pinned release rejects ("unrecognized arguments").
- An Omarchy install can no longer overwrite a piece of someone else's that appears at a name
  Kinocut is replacing: the replacing write stages its temporary file fully, then judges the name
  immediately before the rename, so a file planted during the staging is refused with the typed
  conflict and left standing, with no temporary file left behind. The judgement reads the file's
  change time beside its device, inode and type, because on a Linux filesystem a file made again
  at once takes the inode number the old one freed.
- An install whose directories are unusable — a skills folder that is a symlink whose target is
  gone (`~/.claude/skills` pointing at a removed path), or a chain member that is not a directory —
  is refused as a whole, dry run and real run alike, before any piece is written, instead of the
  dry run promising an install that then failed halfway through with the hook and the first skill
  link already standing. Every planned write (hook, launcher entry and icon, skill folders, live
  theme file, previous-theme record) is preflighted the same way.
- `kino theme omarchy --sync` and `kino theme set`, `mode` and `solid` refuse a data directory no
  write can go through — one that is a file, one with a chain member that is not a directory, or a
  default `~/.mcp-video` that is a symlink whose target is gone — as `unusable_directory`, on the dry
  run and on the real run alike, and leave what stands there as they found it. Before, the dry runs
  promised the write, a real `--sync` reported `live_theme_name_taken`, as if a live theme file of
  someone else's had appeared, and a real `theme set` failed with a raw `File exists` error. A
  directory that stops carrying the write between that check and the write itself is refused the
  same way, never as a name taken. The browser Companion's theme set answers the same refusal over
  native messaging, where it answered `unexpected_error` (`FileExistsError`) and saved nothing.
- `kino theme omarchy --install --dry-run` now reports the `live` entry the real install writes:
  it resolves the preview against the follow setting the run saves first, not against the bay
  standing now.
- A release can no longer escape the revision the release audit checked. The CI-verdict check took its
  answer from the newest *completed* CI run of a commit, so an older pass published while a newer run of
  the same commit was still queued or running; that newer run's failure would land only after the
  release. The verdict now comes from the newest run whatever its state: a queued or in-progress newest
  run is "no verdict yet" and the publish refuses. Every `publish.yml` job checks out the one commit the
  audit verified (named once in the audit job) and re-checks, before building or uploading anything, that
  the release tag still points at it, in the checkout and on the remote (`git ls-remote --tags`, an
  annotated tag followed to its commit) — a tag moved after the audit fails every remaining job. Before,
  the tag was read from the checkout's own refs, so a tag moved on the remote after the checkout went
  unseen. The hand-run npm, GHCR and MCP Registry recovery paths now go through the same audit job
  instead of skipping it.
- Temporal inspection no longer loses a corruption diagnostic it cannot place. A decoder diagnostic
  printed after the last decoded frame used to be dropped when the decoded range already reached the
  media end, and a decoded frame with `duration_time:0` silently cleared a pending diagnostic without
  recording anything. An unresolved diagnostic is now reported over the span from the last decoded frame
  to the decoded end (over the undecoded tail when there is one, as before), a zero-duration frame leaves
  the diagnostic pending for the next frame or that end-of-range report, and the inspection's coverage
  scope accordingly stops claiming a complete bounded decode.
- `kino review-ui` no longer removes or replaces symlinks it did not create. Reopening a bay cleared
  every link named `media` or `media.<ext>` in the folder, whoever made it: a link of the user's own
  by that name was silently deleted (its target was never touched), and one that happened to match
  the new clip's extension was silently retargeted. Every link Kinocut creates is now recorded in
  the output ledger by the link's own identity, and only a link that is still that recorded object
  is replaced or cleared; anything else is left alone and the open is refused with the existing
  `media_name_taken` message asking to rename or move it.
- The Video Receipt's `Audio` fact no longer calls an audible clip silent. FFmpeg's loudnorm prints
  no integrated loudness for a clip too short to gate one — a 200 ms tone measures `input_i=-inf`
  at a loud −17.8 dBTP true peak — and the card turned that into `silent`. Silence is now decided
  from the measured true peak's energy, never from the gated loudness alone: such a clip reads
  `too short to measure loudness · −17.8 dBTP`, a clip with no readable true peak still decides
  from the loudness as before, and `none` and `silent` keep their meanings.
- A frame-indexed `silence_cut` (`ranges_frames`), and the workflow's `frame_cut` step, dropped the last
  frame of the cut on FFmpeg 7.1 when the source had audio. FFmpeg 7.1's command line could discard the
  final video frame of a filter graph whose audio branch ended first, and Kinocut rendered the cut picture
  and its trimmed audio from one graph. The trimmed video is encoded on its own now and the trimmed audio
  is muxed in after it, which is exact on FFmpeg 6, 7, 8 and 9. The whole test suite runs on FFmpeg 6, 7
  and 8 in CI now, on request; that run found this.
- `video_body_swap` called directly with overwrite consent deleted the file at the output path when the
  render failed before it wrote anything or the proof refused the render. The engine's direct path now
  renders into a private workspace next to the output and replaces the output only after the proof
  passes, as the guarded path already did, so an existing file survives a failed or refused render.
- Under `trim_audio`, `video_body_swap` did not compare the codec's private data: a render that decoded
  to the approved samples from other private data passed. Each stream's configuration is compared now,
  everything short of the encoded bytes.
- Rescue receipts record an operation's `input_sha256` from the bytes read before the repair ran; an adapter that rewrote its input while repairing was receipted against the rewritten file.
- A release is published only from a commit whose newest CI run passed (one still queued or running
  counts as no verdict). The required test jobs no longer report success for checks they skipped: when
  the change classifier does not succeed, or the run is started by hand, every check runs (a master
  push whose exact tree its pull request already tested in full excepted; that earlier run must have
  really executed the tests). Eleven jobs
  that depend on the classifier carried no status function in their condition, so GitHub skipped them
  when the classifier's own job failed, and a skipped job counts as success; each now runs on that
  failure, a cancelled run stays cancelled, and a test parses every workflow and fails while a job gated
  on another job's output lacks a status function. A shared media fixture that an installed FFmpeg
  cannot encode now fails the tests that need it instead of letting them skip, and each system's runtime
  lane fails when too few of its tests ran.
- `video_audio_bed`, `video_body_swap` and `video_salvage` work on macOS and Windows. Since 2026-07-13
  they had failed there with "immutable verified source snapshots are unavailable" and a retry hint that
  no parameter could satisfy, because the tamper-proof copy of the approved source was built with Linux
  kernel seals only. Each system now uses the strongest mechanism its kernel offers: Linux keeps the
  sealed memory file, macOS holds an unlinked file by a read-only descriptor that its kernel refuses to
  reopen for writing, and Windows keeps the private copy open without write or delete sharing. On
  Windows the copy is a file in the operation's workspace next to the output until the render ends; a
  process killed outright mid-render leaves it behind.
- `video_body_swap` and `video_salvage` failed on FFmpeg 9 with "incomplete stream hashes": FFmpeg 9
  made version 2 the default format of its stream-hash output, and Kinocut read only version 1. Both
  versions are read now, the stream hash is taken from its own field (version 2 can append the hash of
  a stream's coded side data, as on audio with ReplayGain tags), and CI runs an FFmpeg 9 row.
- A failed or interrupted render used to leave a truncated, unplayable file at the output path — and
  with `overwrite=true` it truncated a file that was already there. This applied to the visual effects
  (`effect_vignette`, `effect_chromatic_aberration`, `effect_scanlines`, `effect_noise`, `effect_glow`),
  the grid and picture-in-picture layouts, burned-in subtitles and animated text, the counting and
  progress animations, the eight glitch effects, the glitch-shader frame assembly, the glitch and
  pixelate and morph transitions, and the object-matte cutout video and cutout still. Every one of them
  now renders or saves into a staging file next to the output and replaces the output only after the
  write succeeds, the same way the conversion and editing tools already did, so nothing is left at
  the output path when a render fails and an existing file survives untouched.
- On FFmpeg 9, `video_inspect_temporal` under-reported corrupt video: FFmpeg 9 words the corrupt-frame
  decoder message with a nested component prefix (`[vist#0:0/codec @ ...] [dec:codec @ ...] corrupt
  decoded frame`) that the inspection parser did not recognise, so only frames that also printed an
  older-style diagnostic were flagged as `corrupt_frames` and a file whose corruption printed solely in
  the new wording could pass inspection as completely decoded. The parser now reads both wordings, so
  every corrupt decoded frame is reported and the motion report no longer claims complete decode
  coverage for media FFmpeg called corrupt.
- `video_salvage` read the hash of a decoded frame from the last field of FFmpeg's frame-hash line. In
  the same version 2 format a packet that carries coded side data gets the side data's hash after the
  frame's own, and that was the value taken: two different frames with the same side data then compared
  as equal, and a check could also fail on a picture that did not differ. The frame's hash is read from
  its own field now, and a line with a tail of another shape makes the whole sequence unavailable
  instead of dropping one frame. Salvage decodes to raw frames, which reach FFmpeg's hash writer
  without side data, so no render could print that tail; a stream copy out of an MPEG-TS does, and the
  tests use one, on the FFmpeg matrix.
- `video_body_swap` rejected a standalone audio file (WAV, MP3, FLAC, OGG, Opus) as the approved
  audio with "approved audio preservation gate failed", although the render had not changed a byte of
  it. The proof compared the codec tag, the time base and the packet count, which the output container
  decides. It now compares what decides the sound of each stream (codec, sample format, sample rate,
  channels, the channel layout FFmpeg gives it, bit depth, the content of the codec's private data)
  and the hash of its encoded bytes, so the same audio passes in another container that carries it
  unchanged. On FFmpeg 9.1, 17 of the 19 renders FFmpeg can produce across WAV, MP3, FLAC, OGG, Opus,
  M4A and ADTS into MP4, MKV and MOV were rejected; all 19 pass now. A raw ADTS mix passes through a
  lossless canonical remux: FFmpeg's ADTS demuxer hands out every frame with its seven-byte header
  on and every container strips that header again when it stores the stream, so the proof reads the
  approved mix in the stored form, headers off with the AudioSpecificConfig they state, while the
  persisted audio fingerprint keeps naming the headered file. A 5.1 FLAC passes into MP4, which
  labels it `5.1(side)`: FLAC's bitstream fixes the channel order, so the layout is read from the
  channel count and the two files decode to byte-identical six-channel PCM. A render is still
  refused when a codec that does not fix the channel order would be heard with another layout than
  the approved mix states (a `5.1(side)` PCM mix into MKV, which states no layout, is still
  refused), and FFmpeg 9.1 does not write FLAC or Opus into MOV, so those renders fail before the
  proof runs. The approved audio is read before the render under every duration policy, a refused or
  failed render leaves no file at the output path, and a render that changes only the content of the
  codec's private data is refused, where only its size was compared before.
- The audio mixer's NumPy path wrote a bad sample where the pure-Python path refuses. A NaN sample
  became silence and an infinite sample a full-scale click, each with only a warning on stderr, and
  a buffer longer than its destination was cut to fit instead of raising. Whether a bad render
  failed or shipped silently therefore depended on whether NumPy was installed. The NumPy path now
  raises what the other one does (`ValueError` for NaN, `OverflowError` for infinity, `IndexError`
  for a buffer too long); finite input is untouched and the two paths stay bit-exact.
- A 10-bit PQ or HLG export made where FFmpeg has no `zscale` or `tonemap` filter came out tagged
  BT.709 without being tone-mapped: dark and flat, while every player read it as ordinary SDR, and
  nothing warned. The export now keeps its HDR tags and says so, so a player that honours tags
  tone-maps it, and Kinocut warns. Measured on a PQ test clip (luma, 0–255): a 203-nit patch reads
  148 against 193 when really tone-mapped, and a 1000-nit highlight 192 against 255.
- Ten-bit BT.2020 input that carries no HDR transfer was re-encoded tagged BT.709 without its colour
  being converted: the chain passed `fast=1`, which skips chromaticity and gamma correction, so
  players read BT.2020 colour as BT.709 and colours came out duller with shifted hues. The test
  that covered the chain checked the tags, so it could not see this. Measured on a lossless BT.2020
  clip holding a saturated red (0.75, 0, 0), read with the output's tags: the red came out 191
  instead of 237 (236.5 by zscale's own conversion); mid-grey is unchanged.
- `packaging/omarchy/install-omarchy.sh` looked for Omarchy's theme directory only in the legacy
  config location, so on a current Omarchy install it printed "Omarchy theme directory not found"
  while `kino` was in fact following the theme. It now resolves the directory the way kino does (an
  explicit `KINOCUT_OMARCHY_DIR`, then the state directory, then the config directory, honouring
  `XDG_STATE_HOME` and `XDG_CONFIG_HOME`) and prints the directory it found.
- A frame-indexed cut of a variable-rate file whose stamps sit off the frame grid lost or repeated a
  kept frame. took times off each kept frame's own stamp and let `fps` round the result into a slot:
  a frame at 150 ms, exactly on slot 5 at 30 fps, took slot 2's picture after its 67 ms gap, and a
  range starting at 20 ms folded two frames onto one; 2.5.0 cut two of the three files right. Now
  each kept frame is stamped at its own slot, less the keep's first slot and the gaps before it; the
  three files cut right on FFmpeg 9.1, 7.1.6 and 6.1.1.
- A frame-indexed cut of a file whose frames carry no duration lost the last kept frame. The stream
  ended on its last frame, and `fps` writes a frame only once something passes it, so the cut
  refused as one frame short; 2.5.0 cut it. Now the stream's end is put one frame past whatever came
  last and no frame's own stamp moves; found while proving the row above, and covered by a
  differential run of 311 cuts over 35 sources in which nothing 2.5.0 cut right is cut wrong.
- A frame-indexed cut of an MPEG-PS file refused a collision that is not there. A per-packet `dts`
  fallback read the decode clock as the presentation clock; 2.5.0 cut it. Now the decode clock is used
  only when no packet in the listing presents.
- A collision could hide behind a long reorder. The window read stopped two seconds past its end: a
  reference frame of a 5 fps file with sixteen B-frames presents 3.4 s after it decodes, and the
  collision behind it was accepted, one frame dropping in silence; at one frame per second the same
  reorder outran even a ten-second tail. Now the window is read by packet count until the file ends
  inside it or thirty-two shown pictures have passed it; both refuse `frame_cut_slot_collision`.
- A trimmed file's clock began at its first listed packet. The trim's clock began at its first
  listed packet, not its first shown picture, so `[[154, 155]]` at 15 fps on a file trimmed at 1.7 s
  passed as one frame. Now the cut begins at the earliest presentation time among the shown packets, and
  refuses.
- The frame cut's collision message named keep-relative labels as source frames: "frames 4 and 5"
  for slot 4. It now names the slot of the cut's rate and both times in whole microseconds.
- `kino theme omarchy --install` where one skills folder has two spellings (`~/.claude/skills` a
  symlink to `~/.agents/skills`) planned both spellings, wrote the theme hook and the launcher
  entry, then refused the second with `skill_link_taken`. It now plans the folder once, by its
  resolved path; the plan, the conflicts, the link and the removal agree.
- `kino theme omarchy --remove --dry-run` with a conflict printed `Would refuse: …` and then `Would
  remove: theme hook` and `Theme: back to …`, where the real run removes nothing. It now prints its
  refusals and nothing else.
- `kino theme set`, `theme mode` and `theme solid` with `--dry-run` set the theme and wrote
  `theme.json`; 2.5.0 had no such flag on these commands. They now print `Would set …` and write
  nothing.
- The theme configuration file's mode was set by path after the rename, so a symlink swapped in at
  the name in that instant took `0600` onto whatever it pointed at. Now the mode rides the file
  Kinocut wrote, through its descriptor.
- A review link or skill link whose private staging name is already held: the refusal's cleanup
  unlinked the occupant: a file of someone else's at that name was deleted. Now a name held before
  the draw is left standing; the typed refusal is unchanged.
- A verified snapshot copy whose descriptor wrap refuses left the descriptor it never took over
  open, so each failure cost one more. It now closes the first wrapper and both raw descriptors
  before it raises.
- The verified snapshot on macOS: a hard link made between the copy's creation and the removal of
  its name kept a writable name on the copy, which was handed out as held. Now it refuses
  `source_identity_changed`; the other name is left standing.
- `kino theme omarchy --remove`, a conflict's message read "Nothing was removeed". It now reads
  "Nothing was removed."
- A link Kinocut publishes (the review pages' media link, the `kinocut` skill link) is read back
  under its staging name before it is moved into place and once more right before the move. A file
  or a link of someone else's that appears at that name is refused and left standing, and a failure
  removes the staged name only while it still holds the link Kinocut made.
- A link replaced at its public name before its receipt is written is not receipted. The refusal
  says the published link was replaced, not that nothing was published.
- A snapshot copy that fails while wrapping its descriptors closes each descriptor once, so a
  file opened on a reused descriptor number stays open.
- A frame-indexed cut of a stream-copied trim that opens on discard-marked preroll and a reorder read
  512 packets and stopped inside the reorder, so the cut's origin was two pictures late: a cut of 29
  frames answered 27, one frame at half the source's rate was refused `frame_cut_slot_collision` without
  cause, a 539-frame cut kept 531, and a trim with 8,701 preroll packets was refused
  `frame_cut_slots_unmeasured`. 2.5.0 cut each right. The first read now grows until the file ends inside
  it or it holds thirty-two shown pictures, and the cut is measured from the first picture it shows.
- A frame-indexed cut of a window that pulled its seek back to find a keyframe and was then read in two
  parts began the left part at the window's own beginning, where the keyframe no longer was, so the
  pictures up to the next keyframe went unmeasured. The left part now keeps its parent's seek and listing.

## 2.5.0 - 2026-12-26

Kinocut aligns every UI surface onto the offline Edit-Bay Basalt × Resonant Thin-Membrane Cinema-Glass design
system (`kino theme`) across Hermes Desktop Studio, Chrome/Chromium/Brave MV3 Companion, projection-gate and
blinded A/B split-wipe review pages, `< 4 KB`-CSS inline review cards, and offline audio audition decks.
Under the hood, `O(1)`-buffer FFmpeg streaming sinks cut aggregate peak heap **`186.76x`** (up to **`1,716.79x`**),
vectorized audio/mix/BPM DSP accelerates 9 hot-path kernels **`45.20x` aggregate** (up to **`106.79x`**),
warm Revideo dependency reuse hits **`300.20x`**, `KINOCUT_COMPACT_SCHEMAS=1` trims **`35.2%`** of full MCP
schema bytes, and reversible frame-indexed voice-editing joins the Forgejo-to-GitHub port batch.

Full narrative and benchmark tables: [2.5.0 release notes](docs/status/2026-12-26-2.5.0-release-notes.md).

### Agent-facing release summary

- **What agents can do now:** Run `kino theme <status|list|set|mode|solid|css>` to pick between three
  offline Edit-Bay grades (`01 Calcite` / `silver-halide`, `02 Edit Bay` default / `ecn2-bath`,
  `03 Safelight` / `safelight-fixer`) across tuned Light/Dark polarities and opaque `.kc-solid` mode;
  install Kinocut directly from repo-local Claude Code and Codex marketplaces
  (`.claude-plugin/marketplace.json`, `.agents/plugins/marketplace.json`, #932); and compile reversible
  frame-indexed removal edits through `kinocut.conversation` (#931).
- **What got safer and faster:** Every bay state passes worst-case optical contrast floors across
  `D1..D3` plate hotspots (live `text >= 11.75:1`, CI floor `>= 10.5:1`; `muted >= 10.54:1`, floor
  `>= 7.5:1`; `dim >= 7.46:1`, floor `>= 6.02:1`; `accent >= 5.40:1`, floor `>= 4.5:1`), `D4` Bay
  Inspector over both `#000000` and `#ffffff` frames (`text >= 5.21:1`, `muted/dim >= 4.65:1`),
  semantic Video Receipt signals (`--kc-cyan`, `--kc-amber`, `--kc-magenta`, `--kc-mint`,
  `>= 5.48:1`), and light primary controls (`--kc-action >= 7.60:1` resting / `>= 5.56:1` hover), with
  zero external URLs, `forced-colors` / `prefers-reduced-transparency` / `prefers-reduced-motion`
  resets, and `0o600` atomic theme persistence under `crush_home()/theme.json`. Streaming FFmpeg sinks
  cut aggregate peak heap `186.76x` while preserving `_run_ffmpeg_bytes` and pure-Python fallbacks;
  `revideo_deps_cache` keeps `KINOCUT_OFFLINE=1` fail-closed; and `kino doctor` flags newer PyPI
  releases while honoring `--offline` and `KINOCUT_OFFLINE=1` (#934).
- **Compat note:** CLI command count moves from 179 to **180** (`theme` added); MCP tool count stays
  **210** (`all`) / **18** (default). Compatibility shim `mcp-video` advances to `1.6.28` pinning
  `kinocut==2.5.0`.

### Added

- **Bundled SIL OFL-1.1 typeface notices for Cinema-Glass UI.** Added third-party attribution in `THIRD_PARTY.md` and `kinocut/fonts/OFL-NOTICES.txt` / `extensions/chrome/fonts/OFL-NOTICES.txt` crediting Florian Karsten (`Space Grotesk` 700 display headings), Tokotype (`Plus Jakarta Sans` 400/700 UI and control copy), and JetBrains s.r.o. (`JetBrains Mono` 400/600 tabular timecodes, KeyKode rails, LUFS meters, and SHA-256 receipts) alongside The Chakra Petch Project Authors (`Chakra Petch` outlined wordmark).
- **Edit-Bay Basalt × Resonant Thin-Membrane Cinema-Glass UI system and `kino theme` CLI.** Single-pass
  thin-membrane optical glass (`D0..D4`) plus live low-resolution `<canvas>` video-bleed backlight
  (`.kc-ambient-bleed`), `48px` blueprint etch grid, `2px` cyan→amber top playhead, bundled
  zero-network OFL WOFF2 fonts (`Space Grotesk 700`, `Plus Jakarta Sans 400/700`, `JetBrains Mono
  400/600`), HarfBuzz-outlined Chakra Petch Bold 700 `KINO`+`CUT` vector wordmark, faceted K-camera
  crest, and named Video Receipt semantic signals (`--kc-cyan`, `--kc-amber`, `--kc-magenta`,
  `--kc-mint`). Backed by `kinocut/film_chemistry_palettes.py`, `kinocut/film_chemistry_themes.py`,
  `docs/DESIGN-SYSTEM.md`, `kino theme` (`status`, `list`, `set`, `mode`, `solid`, `css`, `--json`),
  and `tests/test_film_chemistry_themes.py`. Three bay grades (`01 Calcite` / `silver-halide`,
  `02 Edit Bay` default / `ecn2-bath`, `03 Safelight` / `safelight-fixer`, with short aliases
  `calcite`, `spar`, `edit-bay`, `basalt`, `bay`, `finishing`, `01..03`) × two polarities (6 verified
  states) plus `.kc-solid` opaque mode roll out across Hermes Desktop Studio
  (`plugins/kinocut/desktop/plugin.js`, host `--ui-*` tokens and named-color `color-mix()` film tokens,
  zero literal colors), Chrome MV3 Companion (`extensions/chrome/`),
  `kinocut/multipliers/review_ui.py` (single + blinded A/B split-wipe), `kinocut/review_card.py`
  (`< 4 KB` compact CSS preserving the 480 KB preview cap), and `kinocut/audio_sync/audition.py`.
- **Track A pre-launch distribution & AgentReady discovery prep.** Added `"mcpName": "tech.kyanitelabs/kinocut"` to `npm/package.json`, expanded `server.json` with local `stdio` `npm` and `oci` (`ghcr.io/kyanitelabs/kinocut:2.5.0`) package entries plus matching `Dockerfile` OCI ownership labels and multi-arch GHCR release/recovery jobs in `.github/workflows/publish.yml` (with anonymous-pull fallback guard for first-time GHCR visibility). Added `.well-known/mcp.json`, RFC 9727 `.well-known/api-catalog`, Schema.org `application/ld+json` in `index.html`, and complete `llms.txt` / `docs/llms-full.txt` / `server.json` / `.well-known/` staging in `.github/workflows/pages.yml`. Added Windows `HKCU` Native Messaging registry registration and cleanup in `kinocut/native_messaging_install.py` (skipped when `--target-dir` is overridden unless opted in). Added root `flake.nix` (bundling `ffmpeg`) and `packaging/aur/{PKGBUILD,README.md}` (tracking published `2.4.0`). `published_version` remains `2.4.0` until release publication.
- **Claude Code and Codex repo marketplaces.** Ported Forgejo #464: added
  `.claude-plugin/marketplace.json`, `.agents/plugins/marketplace.json`, and
  `scripts/sync-host-manifests.mjs`. (#932)
- **Release update check in `kino doctor`.** Ported Forgejo #468: warns when PyPI serves a newer Kinocut
  release; skips network checks under `--offline` or `KINOCUT_OFFLINE=1`. (#934)
- **Voice-editing conversation kernel (V02 of the KLH-278 epic): durable, reversible, frame-indexed removal
  sessions.** `kinocut.conversation` (controller, context, `time_ranges` D1 rule, compiler) and
  `kinocut.contracts.conversation` (contract version 1: `TurnEnvelope`, `EditProposal`, `SessionSnapshot`,
  `CommandReceipt`, `Clarification`) turn typed proposals into journalled commands; `kinocut.projectstore.conversation`
  is the append-only command journal with payload dedup, `stale_revision` / `superseded_epoch` / `command_id_reuse`
  rejections, exactly-once crash reconciliation, stable cut ids and labels, and undo/redo as forward revisions
  (`projectstore.edit_projects.redo`). No public CLI/MCP tool changed. (#931)
- **Frame-indexed `silence_cut` descriptors (`ranges_frames` + `frame_rate` + `frame_count`).** The kernel normaliser
  accepts the integer form beside the legacy float `keep_segments` form (legacy operation ids are unchanged) and lowers
  it to one internal `frame_cut` workflow step. Nothing is coerced: a float, bool or numeric string for any frame, rate
  term or count is refused with the typed `invalid_record`, never truncated into the id of the integer plan it
  resembles. (#931)

### Changed

- **Performance, DSP, and CLI routing consolidation.** Vectorized audio/onset DSP kernels
  (`kinocut/audio_sync/onsets.py`, `kinocut/audio_engine/`, `kinocut_sound/mix/_wav.py`) with stdlib
  fallbacks; added NumPy pixel-energy reframe (`kinocut/engine_resize.py`), stat-keyed `outputs.jsonl`
  ledger caching (`kinocut/publication/_ledger.py`), multi-input `-ss` contact-sheet seeking
  (`kinocut/review_card.py`), and shared `file_sha256` / `_model_dump` helpers; switched all 180 CLI
  commands to lazy single-parser/single-handler dispatch with deferred `rich` imports; and added
  `O(limit)` reverse-chunk tailing plus hardlink rejection in `kinocut/request_log.py`. Verified median
  hot-path timings (`benchmarks/v25_hotpaths_results.json`, 5 iterations, Python 3.14.6):
  - `visual_intelligence.analysis._frame_mad_and_shift`: `0.865 ms -> 0.015 ms` (`57.69x`, `-98.27%`)
  - `audio_sync.onsets._envelope` (cold first-call): `324.152 ms -> 1.722 ms` (`188.27x`, `-99.47%`)
  - `audio_sync.onsets._envelope` (warm): `12.681 ms -> 0.690 ms` (`18.38x`, `-94.56%`)
  - `kinocut_sound.mix.layer_ducking.duck_pcm_in_place`: `24.690 ms -> 0.587 ms` (`42.08x`, `-97.62%`)
  - `kinocut_sound.mix.layers.fill_layer`: `40.746 ms -> 0.072 ms` (`564.35x`, `-99.82%`)
  - `kinocut_sound.voice_consistency.distinctiveness`: `7.148 ms -> 0.296 ms` (`24.17x`, `-95.86%`)
  - `audio_sync.phase_stack`: `6.799 ms -> 0.831 ms` (`8.19x`, `-87.78%`)
  - `engine_resize._axis_energies`: `7.059 ms -> 0.113 ms` (`62.58x`, `-98.40%`)
  - `publication._ledger._entries/owns`: `2.011 ms -> 0.017 ms` (`116.95x`, `-99.14%`)
  - `request_log._tail_records` (opt-in diagnostic log, `KINOCUT_REQUEST_LOG`): `7.639 ms -> 0.050 ms` (`152.77x`, `-99.35%`)
  - Cold CLI & MCP import median: `--version` `67.693 -> 41.401 ms` (`1.64x`, `-38.84%`), `--help` `66.209 -> 42.125 ms` (`1.57x`, `-36.38%`), `info --help` `64.914 -> 44.122 ms` (`1.47x`, `-32.03%`), `trim --help` `66.409 -> 43.984 ms` (`1.51x`, `-33.77%`), `import kinocut.server` (cold) `238.482 -> 246.260 ms` (`0.97x`, `+3.26%`).
- **Streaming compute & memory pipeline optimizations.** Added bounded streaming FFmpeg pipe sink
  (`kinocut/ffmpeg_helpers.py:_run_ffmpeg_sink`), `O(1)`-frame streaming & SIMD kernels for
  `subtitle_ink_probe`, `temporal_checks` (fusing `showinfo` + `rawvideo` into one decode pass), and
  `highlight_discovery`, chunked zero-copy WAV/PCM mixing across `kinocut_sound/mix/`, vectorized BPM
  autocorrelation (`kinocut/music_grid/grid.py`), chunked compressor RMS (`kinocut/audio_engine/core.py`),
  single-accumulator fallback reverb (`kinocut/audio_engine/_legacy_core.py`), and content-addressed
  vendored Revideo `node_modules` caching (`kinocut/revideo_deps_cache.py`, preserving `KINOCUT_OFFLINE=1`
  refusal). All pure-Python / stdlib fallbacks remain intact when NumPy is absent. Verified
  (`benchmarks/v25_compute_memory_results.json`, median-of-5 ms and `tracemalloc` peak KiB, Python 3.14.6):
  - Streaming rawvideo/PCM pipelines aggregate peak heap: `578,291.9 -> 3,096.5 KiB` (`186.76x` reduction)
  - `subtitle_ink_probe._InkFrameSink`: `42.82 -> 7.97 ms` (`5.37x`), `131,640.4 -> 2,417.3 KiB` (`54.46x`)
  - `temporal_checks._TemporalFrameSink`: `1,626.78 -> 39.36 ms` (`41.33x`), `67,635.1 -> 458.5 KiB` (`147.53x`)
  - `highlight_discovery._PcmRmsWindowSink`: `503.77 -> 8.04 ms` (`62.63x`), `379,016.4 -> 220.8 KiB` (`1,716.79x`)
  - `kinocut_sound.mix.pcm_ops`: `265.12 -> 4.10 ms` (`64.68x`), `15,000.3 -> 10,404.0 KiB` (`1.44x`)
  - `kinocut_sound.mix.stems.recombine_stems`: `327.18 -> 3.06 ms` (`106.79x`), `22,970.2 -> 4,268.2 KiB` (`5.38x`)
  - `kinocut_sound.mix.ducking.duck_bed_under_speech`: `321.28 -> 7.26 ms` (`44.25x`), `9,616.5 -> 4,094.7 KiB` (`2.35x`)
  - `kinocut_sound.mix.crossfade.crossfade_pair`: `59.77 -> 1.56 ms` (`38.42x`), `14,321.9 -> 7,084.1 KiB` (`2.02x`)
  - `music_grid.grid._estimate_bpm_from_pcm16`: `26.69 -> 0.70 ms` (`38.25x`), `1,168.6 -> 143.5 KiB` (`8.15x`)
  - `kinocut_sound.mix.automated_routing`: `653.95 -> 12.62 ms` (`51.81x`), `7,736.5 -> 5,748.4 KiB` (`1.35x`)
  - `revideo_deps_cache` (warm symlink hit vs 250-pkg copy, no network): `109.00 -> 0.36 ms` (`300.20x`), `542.6 -> 7.1 KiB` (`76.42x`)
  - 9-kernel in-process aggregate: `3,827.36 -> 84.67 ms` (`45.20x`), `649,105.9 -> 34,839.4 KiB` (`18.63x`, includes immutable returned output WAV bytes).
- **Grouped, scannable `kino --help` output.** Ported Forgejo #462: replaces the 179-command brace list
  with task-grouped sections and close-match typo suggestions. (#933)
- **Hermes Desktop safe-zone guide shows both vertical caption lines.** The 9:16 guide keeps its caption
  band (66 to 78 % of the picture height) and adds the bottom line the safe-area check enforces (92 %, the
  profile's 8 % margin). Kinocut draws a vertical caption's ink bottom at 90 %, between the two, by design:
  the band is a conservative keep-out whose source is unrecorded, and its overlap with a platform's own
  interface has never been measured. A test pins all three numbers and their order (78 < 90 < 92). No
  exported video changes. (#929)
- **Post-`v2.4.0` documentation and maintenance.** Completed `v2.4.0` post-publish cutover (#926), added
  Kyanite Labs contribution terms (#918), linked the fixed-price setup page (#902), pinned 210 tools for
  `all` in both docs with a registry test (#927), refreshed competitive landscape docs (#928), documented
  the local loopback OpenAI-compatible vision QC route (#936), bumped `actions/upload-pages-artifact` to
  5.0.1 (#930), moved duplicate PR guard to `pull_request` (#935), and tightened thread-leak assertions (#937).

- **2-shard Python 3.14 CI coverage critical path.** Added deterministic size-balanced `--shard K/N`
  partitioning in `scripts/run_full_suite.py` and sharded `Test (Python 3.14)` coverage collection in
  `.github/workflows/ci.yml` (`test-shard` 1/2 & 2/2 -> `coverage combine` fail-closed gate).
- **Omarchy live theme bridge & multi-host GUI parity.** Added `kinocut/omarchy_theme.py`
  (`kino theme set omarchy` / `kino theme omarchy [--json]`, `KINOCUT_THEME=omarchy`) mapping light,
  warm-accent dark, and cool-basalt dark Omarchy setups onto `01 Calcite`, `03 Safelight`, and
  `02 Edit Bay` with safe fallback; added `"theme"` action to `kinocut/native_messaging.py` and
  Chrome/Chromium/Brave Companion live bidirectional sync; deduplicated directory-backed review
  bundle fonts into a shared `kinocut-fonts.css` (`-49.7 KB` per additional HTML page) with font
  sync verification in `scripts/sync-host-manifests.mjs`; and added `packaging/omarchy/` plus
  multi-host GUI parity guides (`Hermes Desktop`, `T3 Code`, `Claude`, `Codex`, `Cursor`, `OpenCode`,
  `Gemini CLI`, `Kimi`, `MiniMax`, `Chrome/Chromium/Brave`, `Omarchy`).

### Fixed

- **Christmas Gift runtime, media-quality, startup & token efficiency blitz (measured on Apple Silicon, Python 3.14.6, FFmpeg 9.1).**
  - **Stat-keyed `ffprobe` LRU cache, concurrent `VisualQualityGuardrails`, & single-pass storyboard:**
    `Client.quality_check` dropped from `1,144.8 ms -> 623.4 ms` (`1.84x`), `Client.release_checkpoint`
    from `1,492.5 ms -> 867.6 ms` (`1.72x`), and `Client.trim` cold encoder probes from
    `483.5 ms (4 spawns) -> 188.4 ms (2 spawns)` (`2.57x`) via atomic `0o600` disk caching of FFmpeg
    capabilities in `crush_home()/ffmpeg_capabilities.json` (cold `kino trim` `537.4 -> 452.9 ms`).
  - **Compiled POSIX C `process_guardian` fast path (`kinocut/process_guardian_native.py`):** Drops
    macOS/BSD per-spawn watchdog cost from `15.57 ms -> 4.54 ms/spawn` (`3.43x`) with exact protocol
    parity and automatic fallback (`KINOCUT_NATIVE_GUARDIAN=0`).
  - **Streaming subject tracking, vectorized `mp4_faststart`, & chunked policy hashing:**
    `visual_intelligence._GrayFrameEvidenceSink` drops 600-frame `320x180` peak RAM from `67,500+ KiB -> 5,718.9 KiB`
    (with `O(1)` 2-frame sliding buffer); `mp4_faststart._table` (50k chunks) drops `11.936 -> 0.042 ms`
    (`284.2x`, bit-exact); `repurpose_policy.py` switches to chunked `prefixed_file_sha256`; and
    `highlight_discovery.py` switches to zero-copy NumPy `<i2` views.
  - **Public `merge` zero `start_time` & 10-bit HDR -> BT.709 SDR tone-mapping:** Re-stamps multi-clip
    AAC concat joins so `start_time` lands at `0.000000` (fixing the `0.021322 s` edit-list head lag);
    automatically tone-maps 10-bit HLG/PQ (`zscale`+Hable) or partially tagged `bt2020nc` (`colorspace`)
    inputs to tagged 8-bit `bt709` SDR (or preserves 10-bit HEVC with `KINOCUT_PRESERVE_10BIT=1`); and
    adds opt-in hardware encoder dispatch (`auto_hw` / `KINOCUT_HWACCEL`).
  - **Lazy `engine`/`client` startup & MCP wire token compression:** Added PEP 562
    `kinocut/engine_exports.py` and deferred `client/*` imports (cold `import kinocut.client`
    `190.0 -> 91.9 ms`, `2.07x`; cold `kino info -i` `220.1 -> 141.7 ms`, `1.55x`), extracted
    `kinocut/cli/_dispatch.py` across 10 CLI handlers, and compacted wire `tools/list` descriptions
    (`all` 210 tools `196,448 B -> 177,119 B`, `-9.8%` with byte-identical `inputSchema`;
    `KINOCUT_COMPACT_SCHEMAS=1` drops to `127,244 B`, `-35.2%` / `~17.3k` fewer tokens/turn).
- **Audio DSP key collisions, FFmpeg 9.1 AAC TNS true-peak overshoot, and oscillator/filter parity (#941).** Added `"mode"` alongside `"type"` for `audio_effects` `distortion` (`soft|tube|bit`) and `lowpass` (`static|sweep_up|sweep_down` + `"to"`), exposed all 9 `VALID_WAVEFORMS` on `kino audio-synthesize -w`, rejected non-positive/non-finite frequencies (`freq=0`) while preserving `None -> 440 Hz` defaults in `audio_sequence`, disabled native AAC TNS (`-aac_tns 0`) across `_build_ffmpeg_cmd`, `engine_audio_bed`, and `engine_runtime_utils` so two-pass `loudnorm` clears `-1.0 dBTP`, and aligned NumPy/`scipy` short-buffer and validation guards with `_legacy_core`.
- **Review-card prompt compaction and POSIX long-venv onboarding shebangs (#943).** Compacted `review_card` approval prompts under Hermes's 500-char limit. Complete 64-hex digest and destination binding on long paths requires the separate [#946](https://github.com/KyaniteLabs/kinocut/pull/946) fix. Also accepted `pip`/`uv` POSIX `/bin/sh` long-path console-script trampolines fail-closed in `verify_onboarding_release.py`, and skipped nested git worktrees and local agent dot-directories in `test_version_drift.py`.
- **Test-suite slimming and retained store/ownership safety contracts (#940, #942).** Removed 40% of redundant tests (`~30%` faster hosted CI, `88%` coverage with zero `0%` modules) while retaining distinct conversation-journal, agent-home ownership, and transactional index-rollback safety regressions. *(Merged follow-up [#950](https://github.com/KyaniteLabs/kinocut/pull/950) reports `124/124` 30-day failure-catching/CI-pinned files, no flakes in 10 local runs, serial `process_timing` `46.5s -> 23.0s`, and 2-way `Compatibility (Python 3.11–3.13)` sharding. One hosted `CI` run measured `416s` vs a `1,064.5s` historical 30-day mean, not a controlled speedup benchmark.)*
- **Thread-identity leak assertions (integrated PR #938).** Replaced `.ident` integer snapshots with
  live `Thread` object snapshots (`set(threading.enumerate())`) across `tests/test_bounded_process.py`,
  `tests/test_ffmpeg_progress.py`, `tests/test_process_guardian.py`, and
  `tests/test_quality_signal_reader.py`, preventing OS thread-ID recycling and `_limbo` `ident=None`
  collisions.
- **Pin sweep reads version statements.** Updated `sweep_install_pins.py` so fleet-upgrade and Smithery
  configs advance cleanly during cutovers. (#924)
- **Two-clip joins no longer start video one frame late on the frame-indexed path.** The stream-copy concat used by
  `trim + merge` carried the first clip's audio priming into the video timestamps (first video pts 0.020996 s, 361
  decoded frames for a 360-frame cut). The internal `engine_edit.frame_cut` keeps the listed half-open source frame
  ranges in one decode pass through the concat filter, re-stamped from zero; on the V01 1080p24 oracle fixture the cuts
  [53,77) and [54,78) decode to exactly 360 frames with ids 0..52,77..383 / 0..53,78..383 and audio onset within one
  frame. The legacy float path keeps its previous behaviour. (#931)


## 2.4.0 - 2026-12-12

Kinocut compiles `repurpose`, `video_shorts`, and `shorts_render` onto a single-pass editorial rendering
pipeline with shared source analysis, acoustic/discourse highlight selection, dual-path subject tracking,
word-timed animated ASS captions with extrema ink QA, closed `video_qc_ops`, workload `doctor --for`,
and live Hermes Desktop Studio cards. (#923)

### Added

- **Compiled single-pass repurpose & durable parity (`kinocut.repurpose_compiled`).** Unifies CLI
  `kino repurpose`, Python `Client.repurpose`, MCP `video_repurpose` (via internal `repurpose_variant`
  execution under `ADR 0008`), `shorts_render`, and padded `video_shorts` onto one shared
  `analyze_source -> compile_variant -> render_variant` pipeline with single-encode-per-variant execution,
  shared probe/transcript/loudness analysis caching, single thumbnail/storyboard extraction per variant,
  and enforced `PLATFORM_PRESETS.max_duration` limits. (#923)
- **Editorial highlight selection (`clip_mode`) and subject-tracked `9:16` reframe.** Upgrades
  `highlight_discovery`, `video_direct` planning, and `goal` cutfiles with non-saturating acoustic/prosody/discourse
  scoring (`clip_mode="auto|highlight|full"`, `target_duration`), plus dual-path local `FrameEvidence` tracking
  (pure-FFmpeg motion salience baseline and automatic OpenCV upgrade) feeding damped reframing with
  shot-cut resets. (#923)
- **Word-timed animated ASS captions & extrema ink QA.** Propagates `word_timestamps=True` through
  `ai_transcribe`, compiles real animated ASS keyframes for `captions-bounce`, `captions-slam`, and
  `captions-karaoke` (alongside clean `captions-minimal`, explicit `word_alignment` provenance, and explicit
  `degraded_from` fallback metadata), and checks rendered caption ink across `t=0`, peak animation scale,
  and settled timestamps. (#923)
- **Closed `video_qc_ops`, `video_convert` controls, `shorts_plan_create`, and `doctor --for`.** Moves
  read-only local quality/release tools (`video_quality_check`, `video_release_checkpoint`,
  `video_design_quality_check`, `video_job_status`) into closed `video_qc_ops`, adds explicit `fps` and
  `audio_disposition` (`preserve|mute|remove`) options to `video_convert`, exposes public `shorts_plan_create`
  across all five platforms (`youtube`, `youtube-shorts`, `tiktok`, `instagram-reel`, `instagram-post`),
  and adds `kino doctor --for <repurpose|subtitles|offline-transcription|hardware-export|plan>`.
  Full surface is now `210` MCP tools (`18`-tool default preserved) and `179` CLI commands. (#923)
- **Zero-shoot benchmark manifest and blinded A/B `review_ui`.** Adds `benchmarks/zero_shoot_manifest.json`
  plus `scripts/fetch_benchmark_corpus.py --verify-sha256` (fail-closed under `KINOCUT_OFFLINE=1`) and a
  self-contained side-by-side blinded A/B HTML review comparator outputting `blinded_votes.json`. (#923)
- **Interactive Hermes Desktop review cards, Studio drawer & `video_job_status`.** Registers inline
  `TOOL_MEDIA_RENDERER_AREA` cards with native range-streamed video+audio playback, QC badges, and
  interactive theme-tokenized safe-zone overlays (`9:16`, `16:9`, `1:1`), adds a docked `tool-panel`
  Studio workspace drawer with persistent `ctx.storage` render history, fixes `Reveal` / `Save copy` /
  `Copy path` and `500`-char action submission, wires universal MCP progress reporting and post-render
  `review`/`MEDIA` metadata, and exposes read-only `video_job_status` polling. (#923)

### Changed & Fixed

- Wired `encoder_contract` fallback telemetry directly into `_build_ffmpeg_cmd` and single-pass rendering,
  routed resize/watching FFmpeg probes through `process_guardian` execution, fixed temporal windowing and
  stacked YouTube overlays in `repurpose_end_card`, scoped post-render `attach_review_metadata` probing via
  `preserve_operation_inputs()` to eliminate `_OPERATION_INPUTS` leakage, and sanitized validation error
  messages with `rejected_value()`. (#923)

## 2.3.0 - 2026-12-11

Kinocut now verifies burned captions from rendered pixel ink across 9:16, 1:1, 16:9, `kino subtitles`,
and `video_shorts` (with opt-in `--caption-profile` and a `--legacy-captions` escape hatch for
16:9 and 1:1 repurpose variants), wraps `repurpose` manifest writes inside transactional rollback,
exposes FFmpeg encoder fallback telemetry, aligns optional Pillow security bounds, and verifies host
plugin MCP launchers and sdist pin parity before release.

### Added

- **Explicit encoder contract and failure classification (`kinocut.encoder_contract`).** Adds runtime encoder
  probing (`probe_encoder_available`), deterministic FFmpeg stderr classification (`invalid_filtergraph`,
  `invalid_media`, `encoder_unavailable`), and `resolve_encoder_with_fallback`, so hardware-to-software
  fallback never silently masks broken filtergraphs or corrupt inputs. `convert()` records `encoder_metadata`
  (`requested_encoder`, `actual_encoder`, `fallback_reason`) on `EditResult`. (#920)
- **`kino subtitles --caption-profile vertical|horizontal|square`** and `video_subtitles(caption_profile=...)` lay SRT/VTT
  captions out for that platform's safe area and return the caption verdict as `caption_qa`, read from the rendered pixels.
  Without it the default style and placement stay as they were. (#917)
- **`video_shorts` takes `caption_profile` in its `style` object** (`{"caption_profile": "vertical"}`): the burn-in uses the
  safe-area layout and the ink-judged verdict. The default burn-in keeps the old placement. (#917)

### Changed

- **Every caption verdict describes the pixels its own burn drew.** A burn that kept the default style (`video_shorts`, a
  `kino subtitles` run with `check_captions`, the 16:9 and 1:1 `repurpose` variants) passed caption QA from an estimate of a
  layout it never rendered, while its 22 px captions sat up to 144 px below the platform safe edge. A judged burn is now read
  from the ink libass drew for it (`geometry: rendered`), so that placement is reported as `safe_area` instead of `passed`.
  The default `kino subtitles` run judges nothing and is unchanged. (#917)
- **`kino repurpose` lays captions out for every variant's safe area.** The 16:9 and 1:1 variants now use the `horizontal` and
  `square` layouts and the ink-judged caption gate, as the 9:16 variants have since #910, and the end card is lifted against
  the variant's own safe top. `kino repurpose --legacy-captions` (Python `repurpose(..., legacy_captions=True)`) is the way
  back on those two variants: the old style and placement return, the verdict reports the captions as outside the safe area,
  and the package is not refused for that alone (timing and reading speed still refuse it). 9:16 variants are not affected. (#917)
- **YouTube (`16:9`) repurpose default remains unchanged when no captions are burned.** The horizontal production preset still
  adds no captions unless caption blocks/SRT are supplied, and produces no fabricated passing verdict when nothing is burned. (#917)

### Fixed

- **Release-phase cutover validation and sdist host-plugin pin parity.** `scripts/check_version_drift.py` adds
  `--phase prepared` and `--phase cutover-complete` checks verifying `docs/public_claims.json` parity, published
  `CHANGELOG.md` headings, decoded VS Code and Cursor one-click install links, and bundled `plugins/kinocut/`
  pins inside built source distributions. Executable stdio MCP launcher contract tests (`tests/test_host_plugin_launchers.py`)
  verify every host manifest and confirm clean JSON-RPC `initialize`, `tools/list` (`18` default / `208` full), and
  read-only execution. (#919)
- **Transactional `repurpose` manifest write and run-id tracking.** Writing `repurpose_manifest.json` now runs
  inside the transactional rollback boundary, so a manifest write failure cleans up all run-owned variant files
  instead of leaving an unmanifested package behind while still preserving pre-existing unrelated files. Manifests
  and gate-failure records include a unique `run_id`, `stage`, and `retryable` flag. (#920)
- **Structured status fields on failed optional review cards.** When `attach_review_card` catches an error after
  a finished edit, `review_card` now exposes top-level `code` and `retryable` fields beside `created=false` and
  the redacted `error` payload, keeping `result["success"]` true and never leaking exception message text. (#920)

### Security

- **Consistent `pillow>=13.0.0` floor across optional extras.** Aligns `ai-scene`, `ai`, and `all-ai` in
  `pyproject.toml` to the `>=13.0.0` Pillow security floor already enforced on core client, image, and dev groups. (#919)

## 2.2.2 - 2026-12-10

Kinocut now fills a vertical frame instead of padding it with black bars, fails a release checkpoint on
a padded picture, and refuses a `repurpose` package whose captions failed QA. It adds a T3 Code plugin,
`blur` and `reframe` fill modes, and a conversion format inferred from the destination.

### Added

- **T3 Code plugin (`plugins/kinocut/t3-code/`).** A local host plugin that launches Kinocut over stdio through `uvx`;
  it ships in the sdist with the other host-plugin files. (#891, #909)
- **`blur` and `reframe` fill modes.** `kino resize --fill-mode` and `kino repurpose --fill-mode` (alias `--fit-mode`)
  take `crop`, `blur` (a Gaussian-blurred copy of the frame behind the picture) or `reframe` (an activity-weighted
  crop); `crop` is the default for vertical targets. Python `resize()` takes the same `fit_mode`. (#900)
- **`-i` / `--input` on single-input commands.** `kino info -i input.mp4` works beside the positional input on every
  single-input command, including `kino video-ai-transcribe`; conflicting or missing inputs are rejected. (#900)
- **`video_convert` infers its format from the destination** (`mp4`, `webm`, `gif` or `mov`), and `video_speed` and
  `video_rotate` accept `speed`, `angle_degrees` and `direction` beside their canonical arguments. (#907)

### Fixed

- **16:9 to 9:16 conversions fill the frame.** An omitted fit mode on a vertical target resolved to `pad`, which
  letterboxed the picture. It now resolves to `crop`; square and horizontal targets keep `pad`. (#900)
- **`release-checkpoint` reads the picture geometry.** A padded or letterboxed vertical now fails with a named reason
  (black-bar percentage, active picture, non-native vertical geometry) instead of passing, and brand-dark footage with
  saturated accents is no longer rejected as desaturated. (#900)
- **A clip that opens on black is measured after the black leader**, in every picture window, so a hard cut from black
  no longer fails the framing gate. A clip that stays black still fails. When a checkpoint fails, `repurpose` removes
  only the files it created in that run. (#903)
- **The captions pipeline fails before rendering and cleans up after itself.** `repurpose` renders its caption and
  end-card overlays, or omits caption blocks when transcription is unavailable. `kino direct` probes Whisper at plan
  time (`missing_whisper` with an install hint), a failed apply removes the files it rendered so a retry does not hit
  `output_exists`, and a failed Whisper model download raises `whisper_download_failed`, not a bad-flags error. (#900)
- **`repurpose` fails closed on failed caption QA.** A rendered package whose burned captions failed QA (for example
  safe-area violations) used to report `success=true` with `release_checkpoint.quality.gate_passed=true`. The caption
  verdict is now a gate: a failed, unavailable or missing verdict refuses the whole package with `caption_qa_failed`
  before export, removes every file it rendered, and leaves `repurpose_manifest.json` as a failure record that names
  the failed gates and their reasons. `--min-score 0` and `--skip-release-checkpoint` do not lift it. A refusal no
  longer blocks its own retry: the next run replaces the failure record. (#905)
- **9:16 captions render inside the platform safe area, and caption QA agrees with the pixels.**
  `repurpose` burned SRT/VTT captions with a 22 px legacy style 10 px above the bottom edge while caption
  QA estimated a 64 px, 28-character cue at 90 % of the frame: on a 7-cue whisper track every cue rendered
  about 140 px below the vertical safe edge and the short cue still passed. Captions on 9:16 variants are now
  laid out from the profile (64 px Arial, word-wrapped, stroked, inside the 8 % safe margins, anchored at
  90 % of the height; a cue too long for three lines wraps to the safe width and steps down no further than
  half size), the estimator reports that same layout, and the safe-area verdict is read from ink measured on
  what libass rendered. A cue no allowed layout fits is refused as `safe_area`. The caption QA summary and
  the failure record carry `geometry: rendered`, `safe_area_px` and per-cue `cue_ink_px`. The Shorts flow
  (`video_shorts`) and `kino subtitles` keep the legacy style and an estimated verdict. (#910)
- **`direct` keeps a later clip-selection instruction.** "Make it 30 seconds, louder, but keep the ending" no longer
  drops the ending, and politeness after a removal ("remove the pauses please") no longer raises a question. (#886)
- **A failed review card no longer fails a finished edit.** `video_trim`, `video_merge` and `video_shorts` write
  their review card after the output is on disk. An unexpected error while building that card used to turn the whole
  call into `success=false` with `internal_error` and no `output_path`, for an output that existed. The edit now
  returns `success=true` with its `output_path`, and `review_card` reports `created=false` with the code
  `review_card_failed` (type `processing_error`); its message names the exception's kind, never its text. (#912)

### Security

- **Request log redaction — follow-up to the Legal & Privacy review of #845.** The opt-in request log
  now strips `file://`, UNC and forward-slash drive paths (usernames no longer survive), keeps the scheme
  but drops the credential for `Basic`/`Bearer`/`Digest`/`Token` auth headers, redacts credential keys in
  any naming style (`accessToken`, `refreshToken`, bare `openai_key`, free-text `key=` / `signature=`),
  and redacts person-identifying keys (`artist`, `album_artist`, `voice`, `client`, `owner`, …) by key
  name. JWT triples are redacted. `docs/TOOLS.md` carries the full rule table and the list of what is
  not detected. (#892, which reconciles the allowlist masking that #889 had merged)

### Changed

- **The sdist carries all 21 supported host-plugin files**, the wheel carries none, and the distribution test fails
  closed when one is missing. (#890, #909)
- **A release tag is gated on a fail-closed version-drift check.** `scripts/check_version_drift.py` runs as a CI job
  on every pull request and on the tagged tree before anything is built, and the release cutover sweeps the
  packaged-source `kinocut[...]==` hints before the tag, so a wheel no longer tells its users to install the previous
  release. (#888)
- **Required CI checks report on prose-only pull requests**, so a documentation-only change can merge. (#906)
- `actions/setup-node` 7.1.0 → 7.2.0 and Pyright 1.1.408 → 1.1.414. (#898, #887)

### Documentation and internal tooling

- ADR 0009 records the Chrome extension transport decision. (#904)
- The task benchmark verifies edits, tracks first-call success and records a 120-trial three-model MCP benchmark in
  `docs/research/KINOCUT_TASK_BENCHMARK.md`. (#908)
- The 2.2.0 post-publish cutover is complete: plugin manifests, install pins and published claims name 2.2.0. (#885)

## 2.2.0 - 2026-11-25

Kinocut now ships a local Chrome Manifest V3 Companion extension backed by a fail-closed stdio Native Messaging host.

### Added

- **Chrome Companion MV3 extension (`extensions/chrome/`).** Least-privilege browser companion (`["nativeMessaging", "downloads", "storage"]`, no `<all_urls>`, no `externally_connectable`) with accessible light/dark popup UI, recent-download picker, live Host/FFmpeg/Offline readiness pills, one-click Inspect / Quality Check (`--profile dark-grade` toggle) / Review Card, and spoken-direction plan preview with explicit `Confirm & Render` approval.
- **Local Native Messaging host & installer (`kinocut/native_messaging.py`, `kinocut/native_messaging_install.py`).** Binary 4-byte length-prefixed JSON stdio bridge (`python -m kinocut.native_messaging`) with strict 1 MiB frame cap, 7-action allowlist (`ping`, `doctor`, `info`, `quality_check`, `direct_plan`, `direct_apply` gated on `confirm=True`, `review_card`), `output_operation(overwrite)` enforcement, redacted value-free errors, and OS manifest registration (`--install --extension-id <32-char-[a-p]-id>` for Chrome, Chromium, Brave, and Edge on Linux, macOS, and Windows).

## 2.1.0 - 2026-11-24

Your agent can now cut to the beat, place sound effects on drum hits, re-render only the shots that
changed, and plan a cut from spoken words. The surface is 208 MCP tools / 178 CLI commands (18 by
default, unchanged), and the whole offline path works without a network.

### Added

- **Cut on music.** `kinocut.music_grid` gives Python-authored timelines a rational `bar:beat:sub`
  grid with BPM and song offset, per-cut rounding that never accumulates drift, microtiming, groove
  templates, keyframe lint and rhythm cells. `kino trim` takes `--bpm`, `--fps` and `--offset`; timeline
  JSON takes `"grid": {"bpm": …, "offset_s": …}`. (#878)
- **Audio sync and mix audition.** `kinocut.audio_sync` detects onsets in kick, snare and hat bands and
  places effects with `pocket_lock`, `both` or `avoid_masking` modes, builds sample-phase-stacked hits,
  and exports A/B proxies of premixed alternatives against one picture. No new Python dependencies. (#879)
- **Render only changed shots.** `kinocut.shot_cache` keys a shot by source contents, argv, parameters,
  frame range and upstream digests, reuses matching clips across runs, renders in parallel, splices with
  `-c copy`, verifies the decoded frame count, and returns a receipt with per-shot digests. (#880)
- **Spoken direction to an edit plan.** `video_direct` turns plain words into a deterministic,
  reviewable plan and `video_direct_apply(confirm=true)` or `kino direct "WORDS" -i INPUT --apply`
  executes it (#458). Plans disclose defaults, unknown phrases and at most one question; apply validates
  the whole tool/path/argument chain before rendering and returns per-step receipts on success or
  failure. Both tools live in the `intent` profile and the `video_plan_ops` family. (#870)
- **Offline mode.** `KINOCUT_OFFLINE=1` restricts model providers to loopback and adds LFM3-VL-2B
  vision and 360 direction, an LFM3-Audio-2B transcription backend, FSRCNN upscaling and staged
  BiRefNet mattes, with `kino doctor` reporting `offline_readiness` from local files only. (#881)
- **Watch renders from Hermes Desktop.** The opt-in plugin shows live percent, estimated time left,
  elapsed time, output size and the failure cause in a "Kinocut renders" pane and status bar, with
  keyboard focus, light and dark themes, and reduced motion. (#877)
- **Review a cut on the TV.** The Hermes skill prepares a contact sheet plus a square-pixel proxy,
  sends both to a paired TV, and consumes `APPROVE <id>` / `REJECT <id>` exactly once after checking
  cut, proxy and sheet digests. Proxies keep every audio stream and its metadata, so multi-track A/B
  auditions keep the mix being compared. (#881)
- Opt-in local request log of `(request → chosen operation)` pairs for routing-corpus work:
  `KINOCUT_REQUEST_LOG=1` (or a path) records every MCP operation invocation as a redacted JSONL record
  (paths, URL queries and credential-shaped strings stripped); harvest with
  `python -m kinocut.request_log`. Off by default, local only, no telemetry. (#845)
- **`dark-grade` quality profile.** Footage graded dark on purpose (night, noir, low-key interiors) no
  longer scores as underexposed: `video-quality-check` and `release-checkpoint` take
  `--profile dark-grade`. A black or flat frame still fails. (#760)
- **Multi-platform install configs & one-click links.** Added `docs/INSTALL_PLATFORMS.md` covering VS Code / GitHub Copilot (`vscode:mcp/install` one-click link + `examples/vscode_mcp.json`), Cursor (`cursor://anysphere.cursor-deeplink/mcp/install`), Codex CLI (`examples/codex_config.toml`), Windsurf, Zed, Cline / Roo Code, OpenCode (`plugins/kinocut/opencode-plugin/opencode.json` and `index.js`), Hermes, Claude, and Gemini CLI, plus Codex/OpenAI skill metadata parity (`skills/kinocut-repurpose/agents/openai.yaml`).

### Security

- **Offline & SSRF hardening.** Enforced fail-closed `KINOCUT_OFFLINE=1` network guards across model downloads, transcription, vision providers, and remote media fetchers; restricted local vision adapters to verified loopback endpoints with SSRF/redirect checks and stripped provider credentials from child environments.
- **Atomic publication, C2PA, and overwrite safety.** Hardened atomic media, receipt, storyboard, and C2PA publication paths with no-follow directory-identity checks, hard-link ownership ledger validation, strict overwrite consent, and agent-config/credential home protection.
- **Subprocess and CI/release hardening.** Enforced explicit `stdin=` handling, bounded execution, and process-tree cleanup across media subprocesses, alongside hardened two-phase release cutover and fail-closed verification gates.

### Changed

- `video_trim`, `video_merge` and `video_shorts` now write a review card next to the output by default and
  return it as `review_card` plus a `preview_directive`, so an agent can show the cut without
  a second call. Pass `review=False` to skip it. A card that fails to render is reported in
  `review_card.error` and never fails the edit.
- Shorts render in a single crop-only pass, media and artifacts publish atomically, and Hyperframes
  preview, review and session boundaries are hardened. (#862, #863, #866)
- **O(1) WAL projectstore & lazy hot-path loading.** Reworked projectstore CAS, GC, and ownership appends onto an O(1) WAL (`projectstore._wal`), made `describe_operation` schema loading lazy on the hot path, and bounded onset extraction. (#860, #861, #873)
- **Guardrail speedup (`37 -> <=6`).** Consolidated and accelerated architecture/reliability guardrails from 37 to `<=6` while preserving fail-closed module/function-size, error-hygiene, and subprocess contracts.
- **Hermes Desktop job lifecycle.** Hardened Hermes Desktop plugin active/recent job lifecycle transitions, launcher environment parity, review-card digest verification, and stale-job eviction.
- 33 unreachable modules, the dead BasicPitch bridge and orphaned tests are gone, and Pyright now
  checks only paths that exist. (#864, #876, #882)

### Fixed

- **Zero-clip audio mixing.** Fixed gain-staging, peak headroom, PCM bounds, and audition mix rendering across `kinocut_sound` and `kinocut.audio_sync` so combined tracks avoid clipping.
- **FFmpeg 7.x shot cache, rotation, and masking fidelity.** Fixed FFmpeg 7.x compatibility in `kinocut.shot_cache` concat/keying, display-matrix rotation and reframe geometry, chroma-key/advanced masking, and subtitle/merge guardrails.
- CLI commands that draw a progress bar (`kino trim`, `kino video-ai-transcribe`, …) no longer hang on a
  real terminal. The home-directory redaction stream wrote through Rich's live-display proxy and recursed
  into itself; it now writes to the terminal underneath the proxy, so human output still shows `~` and JSON
  still carries absolute paths.
- Hyperframes cache-directory and browser-launch failures are classified errors instead of generic
  processing failures, and the POSIX probe cache invalidates again when a file changes. (#872, #875)

## 2.0.1 - 2026-11-10

### Fixed

- `video_review_card` works on a plain install. In 2.0.0 it needed Pillow to shrink the
  contact sheet, which only optional extras install, so it failed with
  `No module named 'PIL'`. It now shrinks the sheet with FFmpeg.

## 2.0.0 - 2026-11-10

Your agent now sees 18 tools instead of 20, and through them it reaches every one of
Kinocut's 206 listed tools. In 1.16.5 the default list reached only the 20 it named. The
whole tool listing is also smaller: about 21.7 KB by default (26.5 KB in 1.16.5) and about
178 KB with `KINOCUT_TOOLS=all` (225 KB). That is less context spent before the first
edit. Cuts also leave the terminal: a review card in Hermes chat with an Approve & export
button, and an opt-in Hermes Desktop plugin that shows which Kinocut tool is running.

This is a major release because the default tool list changed. If your agent called one
of the twelve tools that left it, read **Breaking changes**.

### Thanks

- Thanks to [@cnw-L](https://github.com/cnw-L) for quoting the lavfi `movie=` filter value so Windows drive paths survive filter graphs ([#532](https://github.com/KyaniteLabs/kinocut/pull/532)). It shipped in 1.15.3 without credit; this backfills it. Everyone who has contributed from outside the core team is credited in the [README](README.md#contributors).

### Breaking changes

- **The default MCP surface is 18 tools.** An 8-tool hot path (`video_info`, `video_trim`, `video_merge`, `video_add_text`, `video_add_audio`, `video_extract_frame`, `video_shorts`, `video_doctor`), eight operation families (`video_edit_ops`, `video_effects_ops`, `audio_ops`, `video_ai_ops`, `image_ops`, `video_qc_ops`, `video_plan_ops`, `platform_ops`) that dispatch catalog operations, and `list_operations` / `describe_operation` to find one and fetch its schema. Twelve tools left the default list: `search_tools`, `hyperframes_doctor`, `video_add_texts`, `video_convert`, `video_resize`, `video_speed`, `video_validate_text_layout`, `video_quality_check`, `video_review_package`, `video_workflow_inspect`, `video_rescue_inspect` and `video_project_create`. Each still works. `list_operations` replaces `search_tools`, which is still listed under `KINOCUT_TOOLS=all`; for the other eleven, call the family with `{"operation": "<name>", "params": {...}}`, or list it by name with `KINOCUT_TOOLS=all` or a profile that carries it. Family dispatch runs the same code and returns the same result as the named tool. (#663, #717)
- **Read-only tools no longer take `overwrite`.** `video_info`, `video_info_detailed`, `video_doctor`, `search_tools`, `list_operations` and `describe_operation` never write, so they stopped asking for permission to. A client that still passes `overwrite` gets a validation error; drop the argument. (#737, #747)
- **Tool schemas lost their auto-generated titles.** The property titles pydantic derives from parameter names, the `<name>Arguments` / `<name>DictOutput` schema titles and annotation titles that repeated the tool title are gone. Property names, types, defaults and validation are unchanged. A client that keyed on those titles should key on property names. (#718)

### Added

- **Review a cut in Hermes chat.** `video_review_card` writes a self-contained HTML card (contact sheet, facts, and Approve & export / Dig in / Try another range buttons) that Hermes chat shows inline. Reach it through `video_edit_ops` or `KINOCUT_TOOLS=all`. (#723)
- **Watch renders from Hermes Desktop.** An opt-in Desktop plugin, shipped beside the Hermes plugin's `mcp.json`, shows which Kinocut tool is running in the status bar and adds a "Kinocut renders" pane you open from the command palette. (#724)
- **Review a cut on the TV.** The Hermes plugin skill can show a cut on a paired Hermes Gadget TV and map the remote's Approve and Reject to Approve & export and Try another range. The TV needs a URL it can fetch; Kinocut does not serve one yet, and this path has not been tested on a real TV. (#725)
- **Quality gates for screen recordings.** `video-quality-check` and `release-checkpoint` take a content profile (CLI `--profile`, MCP and Client `profile`): `default` for camera footage, `ui-capture-dark` and `ui-capture-light` for screen captures. Dark-mode demos no longer need a blanket `--min-score` drop, and a blank or black capture still fails. Reports record the profile and its thresholds. (#679)
- **Loudness you can see.** `normalize_audio` returns the measured loudness before (`measured_input`: I, LRA, TP) and after (`measured_output`: I, TP) on the CLI, the Client and MCP. (#699)
- **The 360 flow refuses what it cannot render.** A raw Insta360 `.insv` or a clip that is not a ~2:1 equirect is rejected at intake and again at render, before any decode, with a message that says what to export instead. (#664)
- `qa/run.sh` runs a source-cited catalog of operator journeys against an isolated install, and says which actions it did not cover. (#670)

### Changed

- **Tool text is half the size.** Each parameter's help now sits on the parameter instead of in an `Args:` block in the tool description, and long tool and family descriptions were cut to what an agent needs. Description text across `KINOCUT_TOOLS=all` fell from 62.5 KB to 31.2 KB. (#719, #738, #740, #741, #742)
- The MCP server starts about 25 ms sooner: it loads the receipt contracts only when `video_add_audio` writes a receipt. (#743)
- `video_fix_design_issues` says what it does: it fixes brightness and saturation and leaves audio alone. Use `video_normalize_audio` for loudness. (#684)
- `kino hyperframes-doctor` prints one line per check with a hint and exits 1 only when a required check fails. (#681)
- The docs were rewritten from the code: tool, command and client indexes are generated, and pre-2.0 audits and roadmaps moved to `docs/archive`. (#750, #752)

### Fixed

- MCP `resources/list` was empty in 1.16.5; the resources are listed again. (#658)
- On hardened hosts that refuse a read-open of `/` (some seccomp, LSM and container setups), every output write failed with `Atomic output could not preserve directory identity`. Writes work there now, with the same no-follow guarantee. (#658)
- A killed `kino` command no longer leaves FFmpeg encoding in the background: each command runs under the orphan watchdog. It costs about 33 ms per command on Linux and 89 ms on macOS. (#659)
- When brightness and saturation fixes both apply, `video_fix_design_issues` now outputs both. Before, only the last survived while `fixes_applied` listed both. (#688)
- `release-checkpoint` keeps `all_passed` false when any gating check fails; the score gate reports its own `gate_passed`, `min_score` and `failed_checks`. (#682)
- Retry hints name a `kino` command only when one exists. (#687)
- `sound-plan-validate` names the field that failed (`validation_error`, `invalid_plan`, `details: [{loc, msg, type}]`) instead of `unknown`. (#683)
- Text overlays work on Linux hosts without DejaVu Sans, such as Arch: the default font falls back to fontconfig's sans-serif, and per-user fonts in the XDG font directory are found. (#697, #707)
- AI upscaling and the loudness checks work on FFmpeg 9. (#706)
- Polling a render job while its runner writes the next record no longer fails with `render job not found`. (#709)
- Cancelling a mix render on Python 3.11 is no longer silently ignored. (#712)
- Normalized audio keeps its true-peak headroom: a redundant AAC re-encode after normalization is gone. (#667)
- `video_shorts` with `overwrite` no longer refuses its own `.srt` sidecar, and caption offsets stop at the end of the source. (#658)
- Hyperframes preview hands the live preview back to its caller instead of reporting that it exited. (#668)
- `kino review-decide` never narrows the overwrite consent it inherits. (#673)
- An error that repeats a rejected number caps it at 24 characters for plain `int` and `float` values too. (#745)

### Removed

- Three audio bridge modules nothing imported (`kinocut.audio_engine.integrations.librosa_bridge`, `meltysynth_bridge`, `soundfile_bridge`) and the unused `object_matte.temporal.expand_sampled_masks` helper. No tool, CLI command or Client method used them. (#744)
- The `audio-analysis` extra installs only `numpy`, and `audio-all` / `all-ai` no longer pull `librosa` or `msgpack`: nothing imports them now that the audio bridges are gone. `pip install kinocut[audio-analysis]` still works. The lockfile drops 10 packages. (#748)

### Upgrade

```bash
pip install --upgrade kinocut==2.0.0
claude mcp add kinocut -- uvx --from kinocut==2.0.0 kino --mcp
```

`mcp-video==1.6.21` installs `kinocut==2.0.0` for anyone still on the old name. To keep
the old named tools in your agent's list, set `KINOCUT_TOOLS=all` or a profile such as
`profile:editor`.

## 1.16.5 - 2026-10-27

### Added

- Add an opt-in exact probe: `kino info <file> --exact`, `Client.info(path, exact=True)` and MCP `video_info(input_path, exact=true)` additionally report `frame_count` (decoded with ffprobe `-count_frames`), `frame_count_source: "decoded"`, and the raw `r_frame_rate` / `avg_frame_rate` strings exactly as ffprobe reports them. Values that cannot be measured (for example a `0/1` rate) are `null`, never a default. The default `info` output and cost are unchanged; the exact mode decodes the whole video stream and uses a longer probe timeout.
- Add a curated 20-tool default MCP registration, `KINOCUT_TOOLS=all` and profile expansion, hidden-tool discovery, the one-call `video_shorts` flow, the read-only `video_doctor` preflight, eyes-free retry invocations, deferred core imports, and MCP progress bridge coverage. Telemetry, network, and overwrite defaults remain unchanged.

### Fixed

- Restore master CI after the #641/#642 QoL-pass merges: mechanical ruff-format on the 10 drifted files, GitHub-canonical topology test aligned with #645, hidden MCP tools stashed (not deleted) so `KINOCUT_TOOLS=all` can restore them, `video_shorts` decomposed under the 80-line function cap, and hosted FFmpeg apt install given a longer bound plus retries. Do not touch npm/ or the mcp-video shim packaging.
- Pin repo-level skill install recipes to `kinocut==1.16.4` and drop `claude mcp add` / unpinned `uvx --from kinocut` host-mutation instructions. Plugin skills were already pinned; the cloneable `skills/` tree now matches.
- The recipes now track the released runtime: every current install/launch surface pins `kinocut==1.16.5`.
- Ship the Apache-2.0 `LICENSE` file in the npm `kinocut` tarball (`files` now lists `bin/` and `LICENSE`). The published 1.16.4 tarball declared `license=Apache-2.0` without the license text, which Apache-2.0 §4(a) requires to accompany the distribution; the fix surfaces from the next npm release onward.
- Ship the Apache-2.0 license text in the `mcp-video` compatibility package on PyPI: `LICENSE` in the sdist and `<pkg>.dist-info/licenses/LICENSE` in the wheel, plus a License section in the shipped README. The publish gate (`check-built-artifacts.py`) now rejects any wheel or sdist that omits its license text. The published 1.6.19 artifacts declared Apache-2.0 without the text; the fix surfaces from the next mcp-video release onward.

### Acknowledgments

- Exact probe contribution: [@Beritwu](https://github.com/Beritwu), [#599](https://github.com/KyaniteLabs/kinocut/pull/599) (the squash already carries the co-author credit).

## 1.16.4 - 2026-10-23

### Security

- Disable optional vision provider calls by default, even with inherited credentials. Operators must explicitly select `KINOCUT_VISION_MODE=local` or `remote`; `off` disables both legacy adapters. Local product descriptions require a loopback endpoint and disable environment proxies, redirects and cloud fallback.
- Keep the separate fixed Anthropic QC worker unavailable for local/custom product routes. Neither `use_ai` nor `require_vlm` grants network permission.
- Disable Revideo telemetry for installation and rendering unless the operator explicitly sets `KINOCUT_REVIDEO_TELEMETRY=true`.
- Suppress Hyperframes telemetry, passive update checks and automatic skill installation in both command and preview processes. Remove inherited provider credentials and skip upstream captions/analysis during capture, snapshots and stills; use host image inspection instead.
- Require explicit Hyperframes telemetry consent for Docker rendering and browser previews outside verified versions 0.8.104/0.8.140; rejected previews leave existing previews running.

### Changed

- Document provider-neutral review through the host's configured image tools and the limits of the legacy provider adapters. Correct the disclosure: product descriptions and optional semantic QC can send frames; FFmpeg color grading is local.
- Existing users of legacy provider calls must explicitly opt in after upgrading. Tool names and signatures remain compatible.

## 1.16.3 - 2026-10-23

### Security

- Refuse existing outputs unless the caller explicitly supplies MCP/Python `overwrite=true` or CLI `--overwrite`. Existing non-media files require inode evidence that Kinocut created them for the same job; agent configuration homes remain protected.
- Publish new files without replacing a destination created during rendering, and apply artifact guards to saved plans, receipts, font/model caches and HLS playlists.

### Changed

- Retain durable receipt/shorts-plan ownership witnesses across worker restarts. Older artifacts without witnesses stay protected; create a new job instead of adopting or replacing them.
- Remove secondary installers from plugin skills, disclose optional network access, and document a small Hermes tool allowlist to reduce per-request schemas.

### Fixed

- Check completed project destinations, including symlink redirects into protected agent homes.
- Preserve MCP request-context annotations and progress reporting on Python 3.14 without exposing context in tool input schemas.

## 1.16.2 - 2026-10-21

### Added

- Accept rational frame rates such as `30000/1001` for `create-from-images` in Python, CLI (`--fps`) and MCP, and add `--list FILE` / `list_file` input with one image path per line so long frame sequences no longer pass through argv.

### Changed

- `create-from-images` now rejects frame rates above 60 (`MAX_EXPORT_FRAMES_FPS`) with `validation_error` for Python and CLI callers too; previously only the MCP tool enforced the bound.
- `create-from-images` accepts at most 18,000 images (`MAX_IMAGE_SEQUENCE_FRAMES`, 10 minutes at 30 fps) from positional paths, MCP `images` or a list file, and reads at most `MAX_IMAGE_SEQUENCE_LIST_BYTES` (18,432,000) bytes of a list file. Over-limit input fails with `validation_error` (`too_many_images` / `list_file_too_large`) before any image is checked.
- The MCP `video_create_from_images` tool checks the image count, validates `list_file` with `_validate_input_path`, and enforces the frame-rate range before calling the engine. Rational rates take at most 18 ASCII digits per term.

### Fixed

- Make `create-from-images` frame-exact: N inputs now encode exactly N frames at the requested rate, with no duplicated trailing entry and no float-duration surplus. Even-dimension PNG inputs skip the per-image normalization pass: each is hard-linked into a private directory and its dimensions are read through that link, so a path renamed over or replaced by a symlink after validation cannot reach FFmpeg unchecked. Inputs that are symlinks at link time, are not even-dimension PNGs, or cannot be hard-linked fall back to the normalizer; inputs are never copied.
- `create-from-images` works when the temporary directory path contains `%`.
- MCP Registry: republish `tech.kyanitelabs/kinocut` as the local `uvx kinocut` stdio package. The 1.16.1 registry entry listed only a hosted URL and no installable package. A test now fails if `server.json` advertises a hosted remote or drops the package, and the release workflow signs in with the `kyanitelabs.tech` domain key for this namespace.
- Compatibility shim `mcp-video` 1.6.17 installs `kinocut` 1.16.2.
- Stop `test_inherited_writer_process_group_is_terminated` from failing intermittently when the process exits between its status checks.

### Acknowledgments

- Thanks to [@Beritwu](https://github.com/Beritwu) for contributing the frame-exact `create-from-images` rewrite, rational frame-rate and `--list` / `list_file` support, input bounds, and regression tests in [#616](https://github.com/KyaniteLabs/kinocut/pull/616), and for working through two review rounds (starting in [#615](https://github.com/KyaniteLabs/kinocut/pull/615)).

## 1.16.1 - 2026-10-05

### Fixed

- Copy source audio directly from its original container in GPU shader and Real-ESRGAN media reconstruction, preserving AAC/MP3 packets, timestamps and codec priming; propagate mux failures and reject missing shader dependencies before extracting media.
- Bound shader frame extraction to its existing 7,200-frame limit plus one overflow sentinel, and retain final encoded audio packets during AI upscaling instead of truncating them with `-shortest`.
- Return typed processing errors when shader dependency probes or render subprocesses fail to start or time out, retaining bounded renderer diagnostics.
- Propagate upscale frame-rate and audio-probe failures instead of treating failed inspection as a default frame rate or absent audio.
- Verify detached render group quiescence on macOS from bounded process-state observations, so retained zombies do not prevent cancellation and resume after descendants stop.
- Use a live process supervisor on macOS, where signaling a group containing only a retained zombie fails despite available nonreaping wait APIs. Cleanup retains process ownership and original exit status.
- Preserve MOV/MP4 faststart and encoded packets for descriptor-anchored macOS outputs by relocating the index through bounded positional I/O instead of reopening shared-offset `/dev/fd` aliases.
- Sign C2PA exports through unique owned staging files and publish only after verification; preserve foreign temporary files and the original export when signing fails.
- Verify object-matte and FSRCNN model downloads in owned staging before publishing the cache, preserving unrelated temporary files and prior cached bytes on download failure.
- Discover FFmpeg 8.1 filters from its two-character capability flags while retaining older three-character flags and exact selected-binary identity checks.

### Changed

- Refresh current website and directory status after verifying the 1.16.0 site and approved social images; retain final owner acceptance, vendor identity resolution and distribution project gates separately.

### Acknowledgments

- Reported-by: [@Mimatovitch](https://github.com/Mimatovitch), [#594](https://github.com/KyaniteLabs/kinocut/issues/594).
Thanks to [@Mimatovitch](https://github.com/Mimatovitch) for reporting [#594](https://github.com/KyaniteLabs/kinocut/issues/594), and [@Zoroassistant23](https://github.com/Zoroassistant23) for investigating it and proposing a patch and test in [#595](https://github.com/KyaniteLabs/kinocut/pull/595). That PR was not merged; a separate cleanup change shipped in [#596](https://github.com/KyaniteLabs/kinocut/pull/596). See the [1.16.1 release notes](https://github.com/KyaniteLabs/kinocut/releases/tag/v1.16.1) for fuller context.

## 1.16.0 - 2026-10-02

- Accept the approved optional icon in MCPB readiness aggregation while requiring every runtime/optional receipt to match the exact allowlisted build inventory.

- Apply the approved colored logo and Chakra Petch Bold700 identity to the README hero, GitHub preview source and licensed vector wordmark; canonical website and GitHub settings cutovers require live verification.
- Include the approved 512px KinoCut icon in the bounded MCPB archive and source distribution; the approved lettering is integrated, while public branding cutover and Desktop import acceptance remain separate gates.

- Align existing operator routes: MCP/CLI audio mixing, CLI ducking/HLS, explicit human motion receipts, 360 intent/review controls, and Python operation estimates. Published surface: 203 MCP tools / 177 CLI commands.
- Persist and enforce MCP repurpose quality/checkpoint policy before durable job success; changed inputs, outputs or frozen policy invalidate evidence.
- Share trim/frame sampling, conversion bitrate/two-pass and normalization controls across Python, CLI and MCP. Explicit zero timestamps remain supported.
- Keep MCP audio mixing responsive by running the synchronous engine in a worker thread; add a bounded concurrency regression.
- Reject invalid, nonfinite and overflowing local operation estimates and bound operation names. Estimates remain dimensionless heuristics, not billing or measured latency.
- Require explicit JSON booleans for MCP audio preservation and repurpose checkpoint/start policies before SDK coercion.
- Reject oversized or duplicate-key audio descriptions before MCP SDK JSON preprocessing; share bounded validation with Python and CLI.
- Resolve native CI bundle/wheel paths from candidate metadata rather than stale release filenames.
- Admit CLI planning/review JSON files through bounded nonblocking regular-file reads before parsing: 1 MiB for intent/sound plans, retaining the post-rescue 4 MiB ceiling. JSON nesting is capped at 128. Oversized, malformed, deeply nested and nonregular artifacts return redacted typed errors before engine dispatch.


### Added

- Python `Client.record_motion_acceptance` records a separate source/report-bound whole-film human-viewing attestation, complete coverage and purposeful-motion/intended-cut dispositions. Invalid or unresolved evidence cannot grant acceptance (#583).
- Explicit `KINOCUT_VISION_MODEL` plus `ANTHROPIC_API_KEY` enables one bounded Anthropic keyframe request through an isolated standard-library worker. No default model, retry or request occurs from SDK installation alone; results cover sampled frames, with live provider accuracy separately unverified.
- Whole-package module/function size guardrails cover both runtime packages, including newly added subsystems.
- Optional MCPB icon packaging accepts only a referenced `icon.png` with bounded regular-file, PNG-structure and archive-inventory validation, using the shared resource limits. No placeholder artwork is bundled; approved artwork and actual Desktop-host acceptance remain separate.

- Missing FFmpeg encoders and filters return bounded structured dependency advisories through existing processing errors. Suggested alternatives require an intentional caller decision; no codec substitution or dependency installation occurs.
- Native Gemini CLI MCP setup examples and an on-demand extended agent guide, with host data-egress boundaries and installed-schema discovery.
- Temporal inspection returns and persists source-hash-bound `motion_coherence` with chronological low-resolution luma-difference windows, coverage/gaps/budget and advisory transition candidates. Frame-budget overflow rejects instead of silently truncating; human viewing and acceptance remain separate (#583).
- Python `Client.mix_audio` layers timed sounds in one AAC encode with picture stream copy, source-audio preservation by default, bounded streaming fades and staged validation; `Client.duck_audio` exposes the existing plain-file sidechain mixer. Neither adds MCP/CLI names or a governed audio-bed receipt (adapted from draft PR #573; issues #572 and #549).
- `Client.ai_color_grade` accepts optional `lut_path` for explicit `.cube` LUTs (#556).
- Deterministic task-phrase aliases for tool discovery, including filler cleanup, resumable renders and subject framing. Exact tool-name matches retain priority; discovery neither invokes models nor establishes optional-backend availability.
- Reproducible runtime-source allocation inventories, output-equivalence microbenchmarks, architecture review, and current ASR/typed-decision research under `docs/research/runtime-allocation/`. Source share is not execution cost; no new ASR, VLM or Jev backend is installed or integrated by this work.

### Security

- Raise security minimums and refresh the lock for MCP, AnyIO, Click, cryptography, PyJWT, pydantic-settings, python-multipart, Starlette and optional Pillow. Optional extras also raise msgpack, setuptools, urllib3 and Torch security floors; TorchVision and required CUDA/Triton packages are resolved compatibly without adding these backends to the base install. A complete 159-distribution lock audit retains only BasicSR’s unpatched SLURM advisory, whose distributed initializer is not called by KinoCut. The legacy BasicSR/TorchVision import incompatibility and actual optional inference remain unverified; an OpenCV fallback does not establish equivalent quality. The prior development environment matched 45 distinct advisory IDs across these packages; these matches do not establish exploitability. Pillow user-image decoding is a plausible exposure. No exploit fixtures were executed. Dependency and artifact audits remain separate from native binaries, model weights and fleet verification.

### Changed

- Detached render jobs call the workflow engine directly, preserving typed failures, cancellation, resume and lineage while removing MCP transport imports. Three-trial same-host import medians changed from 0.847s before repair to 0.452s initially and 0.401s in the pre-review guardian checkpoint; rendering throughput is unmeasured.
- PR safety tests use bounded two-worker file grouping with unchanged selection, assertions and JUnit reporting. The same 257-case baseline measured 204.2s serial versus 112.4s with two workers; full-suite speed is not inferred.
- ASR reuses same-job verified PCM instead of decoding identical WAV bytes twice. Sound policy constants are centralized with compatible aliases and static package exports, resolving thirteen maintenance TODOs.
- Voice-batch receipts expose `loudness=null` and `loudness_assessment_status="not_evaluated"` instead of fabricated -16 LUFS/-1 dBTP compliance. Measured receipt paths retain their evidence; consumers needing loudness must meter the assembled master.
- Support claims select staged local-access MCPB, retain paid generation as an unavailable draft and separate deterministic sound processing from full-episode/listening acceptance. The 1.15.3 release draft and tag remain bound to their original source and notes; these changes shipped in 1.16.0.

- Split Client mask operations and CLI quality renderables into focused modules while preserving public methods, aliases and formatter behavior. Design checks share source-aware, bounded, defensive-copy measurements rather than maintaining divergent analysis paths.
- Signalstats reads compact bounded frame output and computes running means instead of retaining full FFprobe frame dictionaries. ASR frontend resampling uses the installed FFmpeg band-limited converter with disclosed version/policy, bounded PCM input and exact-length checks; native 16 kHz audio bypasses conversion. Source-bound resource and synthetic anti-aliasing trials do not establish model latency, recognition accuracy or speech quality.
- `noise_reduction` defaults to a -50 dB noise floor instead of -25 dB; explicit `noise_level` remains supported (adapted from draft PR #575; issue #574). This conservative default does not establish speech recognition or universal denoising quality.
- Shape masks default to alpha-capable MOV output; explicit MP4 output composites the mask over black instead of pretending to retain alpha (#551).
- Visual review distinguishes frame sampling from semantic assessment. Without an executable scorer, `video_qc_vision` returns `not_evaluated` or `inconclusive`; `require_vlm=true` blocks instead of passing. Installing a provider SDK does not establish inference availability.
- Default D42 voice-style and speaker-identity ports report `d42_voice_seam_unavailable` until a perceptual backend is supplied. Cryptographic audio hashes remain integrity evidence and no longer produce invented voice-similarity scores.
- Detached render cancellation and termination retain stop intent and runner identity until the process group is observably stopped and its job lease is released. Unconfirmed stops remain pending; queued cancellation is immediate. Reconciliation no longer treats an absent liveness callback as evidence that work stopped.
- Host workflow instructions separate source-backed creative proposals from execution and protect names, numbers, qualifications and negations. A prepared plan or model package is not presented as completed inference.

### Fixed

- Match the documented motion-review CLI receipt envelope and accept bounded report files beyond operating-system argument limits. Durable repurpose receipts remain pending during release evaluation and record typed failure evidence on quality/binding rejection, preserving rendered-step hashes and resume progress. Receipt inspection exposes the post-render failure; failed receipt writes withhold the advertised artifact where withdrawal is possible.
- Admit valid longform producer motion reports with a dedicated byte budget, and accept bounded dispositions/watched-interval files so the complete review journey avoids OS argument limits. Preserve inline inputs, source/report hashes and unverified human-attestation semantics. Reject non-object review artifacts with a typed, redacted validation error before routing ordinary or 360 review decisions.
- Return typed validation errors from staged artifact selection, and report publisher verification timeouts as a clear processing error with a nonzero exit and temporary-file cleanup.
- Verify prospective publication claims on the existing publisher runner after registry writes. The live checker uses a temporary claims file and preserves failures without prematurely changing tracked public status or adding another hosted job.
- Include the canonical sound package in Docker builds and execute `sound-capabilities` in the built image. A safe representative build reproduced a wheel with no sound modules and a missing-module CLI failure; the repaired context contains all 156 sound entries and returns capability metadata in a fresh environment.
- Repair canonical console-script ownership after pip replaces older compatibility shims. Safe fixtures reproduced a missing `mcp-video` executable despite `pip check` success; publishing validates upgrades from both 1.6.0 and 1.6.14, reinstalls the canonical wheel without changing resolved dependencies, and verifies all three aliases before and after new-shim removal. Migration instructions include the same explicit repair.
- AI upscaling caps actual frame extraction with an overflow sentinel before model initialization; underestimated metadata cannot bypass the frame budget. Both existing backends stage final media atomically and reject source aliases, preserving prior output on reconstruction failure. Failed OpenCV frame writes and failed source-audio extraction abort instead of publishing shortened or silent media. Native extraction and controlled publication fixtures cover these repairs; model inference and perceptual quality remain separately unverified.
- The metadata-only `mcp-video` compatibility installer delegates console-script ownership to its canonical Kinocut dependency. Removing the shim no longer deletes the canonical `mcp-video` executable; release upgrade checks exercise all three CLI aliases after shim removal.
- Release preparation synchronizes the 1.16.0 Python/npm/registry/staged-launcher candidate with the 1.6.15 compatibility shim. The editable-root lock identity and missing optional matte dependencies are repaired; nine advisory-affected packages are updated, with one required typing-extensions update. Public dependency floors exclude the audited affected versions, including Pillow in optional extras. Published claims stay on 1.15.3 until publication is verified. Fleet instructions require per-consumer package, interpreter, restart and smoke-test evidence rather than inferring rollout from a merge.
- The GitHub Hyperframes integration job explicitly opts into its real-CLI tests and rejects missing, empty or skipped-only JUnit results. Checker-only and CI-workflow changes trigger hosted PR guard tests as well as master code checks; large changed-file lists cannot become false negatives through an early-closing grep pipe. The result guard imports its byte ceiling from shared resource limits and its execution minimum from shared validation policy. Its CLI is pinned to the observed 0.8.104 version, package lifecycle scripts are disabled, and job/install/test deadlines are explicit. The live project fixture rejects lint warnings as well as issues; these checks cover CLI discovery and HTML-project validation, not browser rendering or paid providers.
- Master and hosted PR change detection preserve literal Git pathnames through NUL-separated records. Unicode, tabs, newlines, backslashes and quotes cannot hide runtime changes; rename detection is disabled so removed runtime paths still trigger validation when moved into docs. Failed Git comparisons cannot publish a successful skip. Owned temporary path lists are removed on success and failure, logging escapes filenames, and classification has a one-minute deadline. Real isolated Git fixtures cover root mappings, unusual names, deletion, both rename directions, large lists and failed-reference cleanup.
- Seven Linux FFmpeg setup phases check for both `ffmpeg` and `ffprobe`, use `--no-install-recommends`, and have a 45-minute phase ceiling. Existing Hyperframes' 30-minute job ceiling remains the tighter bound for that lane. Version/filter assertions and explicit FFmpeg-version matrix installs are preserved. The main CI runtime and skip message identify Python 3.14; its legacy status-context name remains stable. These changes reduce installation footprint and bound provisioning stalls without claiming a measured speedup.
- Portable POSIX supervisors release their own stdout/stderr after native completion while retaining group ownership, fixing macOS quality-reader EOF timeouts. Forced-supervisor reader tests preserve genuine descendant-writer deadlines and distinguish native from supervisor identities.
- POSIX command completion retains the unreaped leader until owned-group shutdown; platforms without nonreaping wait support keep a live supervisor and report native status through a bounded private pipe. Cleanup refuses externally reaped identities, preserves original overflow/callback errors, and bounds signal-reader joins. Spawn failures now return redacted typed processing errors instead of raw OS exceptions. Windows startup failure still stops an unassigned suspended child through its stable handle.
- Render cancellation rechecks group quiescence and the lease when shutdown completes during initial verification, avoiding a false pending identity error. Native CI provisions a drawtext-enabled macOS FFmpeg; Windows fixtures check raw font paths and exact platform diagnostics while retaining real render/decode assertions.
- Detached-worker media commands retain their job lease under a parent-liveness guardian, so hard worker termination stops native FFmpeg and ordinary descendants instead of leaving processing alive. Normal commands are reaped. Controllers never signal reusable recorded PIDs: current workers consume stop intent themselves; unresponsive legacy workers remain pending until shutdown is proven. Abnormal zombies still require host PID1 reaping.
- Shared FFmpeg command runners enforce captured stdout/stderr and binary-output ceilings while draining; overflow rejects instead of returning truncated success. Sink writes reject invalid byte counts. POSIX sessions and Windows kill-on-close Jobs clean up owned descendants, including children whose leader exits successfully.
- Timeline and black-measurement metadata use owned stdout sinks with byte checks before disk writes; existing packet, line and deadline bounds remain.
- Anchored publication creates missing ancestry safely, verifies directory/inode identity after replacement and reports detected partial output explicitly. Composite receipt failure after media commits returns the committed media identity without unsafe rollback; exclusive destination-writer ownership remains required.
- Google Fonts downloads run in an isolated deadline-limited worker with allowlisted keys, byte ceilings and bounded diagnostics. Owned cache staging plus structural SFNT/TTC checks reject incomplete tables and prevent interrupted downloads becoming cached success. Windows unresolved font families fail before FFmpeg; macOS resolves Supplemental system fonts.
- AI scene thumbnails have a hard frame ceiling with an overflow sentinel and bounded width/height. Inconsistent duration metadata cannot silently truncate analysis or create unbounded tall thumbnails; invalid and overflowing durations return typed errors before extraction.
- Vision sampling rejects malformed, duplicate, nonfinite or excessive timestamps before extraction. Fixed-origin provider transport bounds successful bodies before parsing, refuses redirects/compression and closes error bodies unread; private request files are removed on every outcome.
- Perceptual voice evidence rejects invalid, nonfinite and out-of-range scores and malformed metadata instead of falsely reporting no drift; backend-detected drift remains authoritative.

- Audio processing rejects severity-tagged FFmpeg decoder errors even when the process exits zero, including ANSI-colored diagnostics on FFmpeg 6. Existing analysis/render/postflight passes are reused; strict flags alone do not establish rejection. Failure diagnostics preserve the actual process exit status and retain at most 4,096 UTF-8 bytes of complete-codepoint context; public messages retain the existing 500-character bound, while existing captured stderr is collected before extraction.
- Native Windows timeout tests verify actual child reaping, closed pipes and reader cleanup without an unsafe dead-PID signal probe. This is a test portability correction; production cancellation behavior is unchanged.
- ASR malformed-format/nonmono header failures retain `qa_input_invalid` before PCM allocation; explicit resource-budget violations retain `asr_over_limit`. Resampler defaults and input limits are exported from the sound package. Source-quality cache regressions verify retries, warm reuse and changed-source remeasurement.
- Design color analysis reports unavailable evidence instead of substituting neutral RGB values; available RGB estimates disclose their approximation. Auto-fixes use shared validated, staged publication, without implying a creative or perceptual acceptance pass.
- Workflow version/capability evidence uses the selected configured executable, caches only unchanged successful probes and retries failures. D41 audio-bed readiness respects configured FFmpeg/ffprobe and required filter availability; executable stat identity is not a content digest or backend execution guarantee.
- Normalization, attachment and ducking consistently select primary audio, use its actual extent/origin and reject invalid finite-number/backend ranges before encoding. Attachment and ducking validate staged AAC with full error-sensitive audio decode, preserving prior output on processing/result failure; genuine silence remains valid input.
- Multi-track picture duration uses bounded presentation packets even when stream duration exists. Added tracks use actual first-audio extent; attachment fades preserve native offsets and placement delay, materialize leading gaps and fade looped tracks at the final window. These additional measurement/decode passes strengthen timing rather than promising lower latency.
- Rescue accepts decimal timing boundaries within operand-ULP roundoff while retaining its existing 0.10-second/two-frame tolerance and rejecting materially out-of-bounds timing. Resume fixtures cancel after the requested repair and verify completed hashes without weakening the renderer; the shared endpoint helper remains compatible with body-swap callers.
- Design analysis respects configured FFmpeg/ffprobe executables through probing and measurement, including empty-PATH environments; audio and no-audio fixtures retain their intended evidence behavior.
- Longform replay bounds and advances chunks, validates finite source-bound transcript timing and preserves distinct repeated-word events with one-to-one overlap matching. Legitimate observed overlap prefixes disclose their trims; contradictory covered content fails instead of inventing trailing timestamps.
- Optional matte inference rejects malformed/nonfinite/batch/channel outputs and source/output aliases before model loading. Reframe verifies its plan-bound source identity before rendering and before staged publication, preserving existing delivery on stale or changing input.
- 360 director endpoint validation requires explicit cloud opt-in for non-loopback/LAN endpoints. Callbacks receive isolated fallback data, cannot rebind the plan source and cannot corrupt fallback through failed mutations; finite source-bounded plans and receipt source checks reject observed changes. These checks do not establish model availability, semantic coherence or immutable source snapshots through all consumers.
- Existing crop, rotate, watermark, fade, reverse, preview, overlay, split-screen, mask, normalize, filter, text, subtitle, stabilize and merge writers stage their output before publication; the single-clip merge copy also uses the owned destination descriptor. Partial writes and pre-publication failures preserve prior output. This scope does not make every engine operation or multi-file artifact a transaction.
- Shared FFmpeg publication binds staged writes to their owned descriptor, separates read provenance from output validation and rechecks publication identity while preserving explicit FFmpeg muxer/codec selector precedence. Composite media and plan files publish independently. Hostile in-place byte replacement and exclusive-writer requirements remain explicit limits; platform verification covers the named native CI controls.
- Progress readers bound unterminated diagnostics and retain subprocess cancellation/kill/reap ownership. Explicit caller deadlines are forwarded into the extracted runner after the aggregate timeout regression; the repaired sequential full-suite gate passed (8,005 tests; 189 skipped). The publication helper accepts its own staged postflight read without mistaking it for the original input.
- Video fades use bounded primary-picture extent and timeline origin, preventing longer audio tails or delayed picture starts from moving fades outside visible frames. Explicit odd crop dimensions reject before rendering; percentage crops derive even encoded dimensions and preserve exact offsets.
- Watermark top-center/bottom-center positions use actual margins; shared pixel, crop-bound, split-screen-layout, preview and media-rate validation reject malformed/nonfinite inputs before rendering. Resize tests use an actual rotated-display fixture rather than relying on an ineffective metadata-only remux.
- MCP rejects undeclared top-level parameters through the actual SDK argument model and advertises the same restriction in all 201 input schemas. Missing, mistyped, nested-invalid and mixed-invalid arguments return bounded structured validation errors without echoing submitted values; handler exceptions remain outside argument-error translation. Numeric-only parameters reject booleans before SDK coercion while explicit boolean fields and existing numeric-string compatibility remain supported. Public signatures and tool names remain unchanged.
- Serialized MCP argument nesting and integer-digit parser limits return the same bounded parameter error instead of leaking raw parser exceptions; handler errors remain separate.
- Audio timeline regression fixtures explicitly preserve delayed picture timestamps across FFmpeg 6/7 and verify source origin/duration before checking mixed audio; signal thresholds and picture-frame checks remain unchanged.
- Multi-track mixing preserves retained source-audio timing relative to the primary picture start and uses picture duration instead of a longer container audio tail. It stream-copies picture and encodes AAC once, then performs a separate bounded audio-only staged decode. Packet-timeline fallback caps producer packets with an overflow sentinel, drains FFprobe through a pre-write byte-limited owned sink, and retains its post-write metadata checks.
- Staged normalization accepts its advertised `.ogg`, `.opus`, `.aif` and `.aiff` output suffixes through the shared output guard.
- Runtime-source auditing reports stale classification manifests with a structured `stale_audit_manifest` error; audit entry-point/function-size regressions cover its maintained architecture limits.
- Hosted pytest failures publish bounded, escaped test-case annotations through the check API, retaining the original suite selection and exit status when raw log downloads are unavailable.
- Hosted safety reuses installed FFmpeg/ffprobe and bounds missing-dependency setup to ten minutes, avoiding redundant package-index refreshes on prepared runners.
- Trim and playback-speed edits render into a sibling staged output and construct their result before replacing the destination; render/result failure preserves existing output. Trim time validation rejects nonfinite values and overflow before FFmpeg runs. This does not make all engine writers transactional.
- Audio normalization selects PCM16 for WAV and AAC for supported M4A/video outputs, reports the observed codec/container, and publishes only after staged codec verification and full error-free audio decoding (#584).
- Hash-bound host loudness requests admit supported local encoded audio/video containers, meter the first audio stream without video decoding, and bind original source bytes to the unchanged EBU R128/true-peak delivery policy; bytes and standalone PCM contracts remain unchanged (#580).
- Project preflight accepts audio-only assets, measures loudness/decode evidence and marks color checks inapplicable rather than fabricating video evidence (#582).
- Accurate trimming seeks the input before decoding while retaining tested frame selections; absolute end is converted to the corresponding duration (adapted from draft PR #577; issue #576).
- Glow blends luma while preserving chroma; vignette darkens edges without the previous color cast (#560, #557).
- Ken Burns defaults to one output frame per input frame at the source frame rate, with continuous zoom, instead of multiplying ordinary video duration (#554).
- Macroblocking restores exact source dimensions for portrait and nonmultiple sizes; static shape masks loop for the bounded video duration and preserve feathering (#552, #551).
- Creation prompts preserve storyboard camera/lens directions and explicitly report generic, noncompiled prompt dialect. Style parsing accepts a bounded heading annotation, rejects malformed/duplicate declared headings and ends blocks at unrelated headings (#581).
- Hyperframes relative render paths resolve from the caller cwd consistently for rendering and output inspection. Still rendering honors `-o` and copies the requested artifact independently of mutable snapshots; missing stills and false render results fail. Still output remains PNG bytes, without extension-based transcoding; omitted output retains the existing snapshot path (#585).
- Cropping uses upright display dimensions and centered offsets for rotation-tagged phone video (adapted from draft PR #579; issue #578).
- Timed video layers and video masks start playback at their declared layer start instead of hiding already-advanced footage. Full-canvas and positioned non-normal blends support opacity and timing windows, with explicit RGB arithmetic; unsupported scale/rotation/mask geometry remains fail-closed (adapted from draft PR #567; issues #566 and #556).
- `add_audio(mix=True, duration_policy="loop_audio")` loops the added track with capped input/output duration. `pad_audio` with mixing remains explicitly unsupported (#555).
- Audio waveform extraction now reads real per-window RMS measurements instead of falling into synthetic output because of invalid FFmpeg metadata options. The overall mean uses duration-weighted linear power; silence stays finite, audio offsets remain aligned, final-window padding is compensated, and opposite-phase stereo is not mistaken for silence. Video decoding is disabled, aggregation frames and metadata output are bounded, and retained compatibility fallback is explicitly marked `synthetic=true`. Audio-only inputs now use the audio-capable probe instead of requiring a video stream (#582).
- Black-frame coverage uses decoded presentation intervals, including the terminal frame and short black spans. Variable frame rates and audio tracks longer than the picture no longer distort the ratio; corrupt or unverifiable decoding reports unavailable evidence.
- Visual quality thresholds receive normalized native 8/10/12/16-bit SDR luma/chroma in full or limited range. Motion measurement negotiates its pixel format before grayscale conversion. These repairs do not establish HDR delivery acceptance.
- Grayscale quality analysis explicitly applies the existing full-range gray convention at every depth, including TV-tagged gray inputs, fixing inconsistent measurements on FFmpeg 6.1 versus 7.1. Native YUV measurements are preserved. Source metadata is cached and shared with audio-stream checks; unusable metadata retries, and ambiguous mixed gray/color video streams report unavailable evidence.
- Quality measurement caching retains only successful, nonempty observations of unchanged source identity and analysis window. Failed observations retry, replaced files invalidate entries, and retained entries are bounded. Filesystem cache identity does not substitute for cryptographic provenance.
- Conversion validates a staged output before publication. Encoding, progress-callback, timeout or postflight failure preserves an existing destination; source and hardlink aliases remain rejected. Other engine writers are not covered by this conversion-specific guarantee.
- Content-addressed re-import verifies stored bytes and records lifecycle repairs without changing immutable manifests or erasing GC history. Backup ownership and interrupted-repair cleanup are checked; availability no longer relies only on file presence.
- A runner completing or failing during a stop request cannot discard its retained identity or overwrite the requested stop outcome before shutdown is verified.
- NIMA thumbnail candidates remain on disk through scoring and are cleaned up on success or failure, instead of being removed before the scorer could read them.
- Longform transcription reuses a Whisper model within one job while preserving decoding options and releasing job-owned references afterward. Voice-roster comparisons reuse extracted features, PCM parsing and palette-label counting avoid per-element Python loops, and pitch analysis bounds temporary windows. No model-quality or end-to-end latency improvement is claimed from these changes.
- Model verification, rescue inspection/verification, sound bindings and project hashing stream SHA-256 input instead of reading entire artifacts into Python memory; checksum verification remains enabled.
- Audio-only loudness, silence and related analysis passes disable video processing while preserving intended streams in delivery renders.
- Every FFmpeg/ffprobe child process now names `stdin=DEVNULL` explicitly (source contract pinned): children can no longer inherit — and consume or block — the MCP stdio protocol channel on any code path (integrator report #547; PR #559 fixed the central runners, this completes the tree).
- Merge transitions and the video-filter path (e.g. `sepia`) now pin `yuv420p` instead of inheriting `yuv444p`, so outputs play in browsers/phones and concatenate with yuv420p segments (#548, #556).
- `layout_pip` no longer passes a full ffprobe command to the raw-args runner — the call failed with `ValueError` on every invocation since the runner split (#550).
- `drawtext` font family names resolve to a concrete font file before reaching FFmpeg; the bare `font=<family>` option access-violated FFmpeg builds without fontconfig on Windows (0xC0000005) (#553).
- The PIL text-measurement font loader no longer fails silently with a `NameError`, which had pushed every measurement onto the fallback path (found while fixing #553).

### Docs

- The repaired local sequential gate passed 8,013 tests (189 skipped, 8 warnings); pinned Ruff and canonical imports also passed. Corrected hosted results remain pending at the pre-push checkpoint and belong to PR #587 exact-head checks.
- Record the merged PR #586 exact-head checks separately from the later whole-repository UltraQA ownership inventory, adversarial findings and focused gates. Supersede the independent four-case native-FFmpeg-six attribution with actual executable/source bindings; the separate native suites and real hosted FFmpeg-six checks remain valid historical evidence.
- Cross-platform core-runtime CI adds publication, compositor and signal-reader regressions after generating the separate clean-runtime receipt. At this pre-publication checkpoint, native Windows/macOS execution remains pending until the eventual PR exact-head hosted checks run; local substitutes and platform skips are identified explicitly.
- Refresh active release discovery to verified PyPI/npm 1.15.3 and compatibility shim 1.6.14; retain explicit GitHub release and MCP Registry drift. Review Google/Gemini audit claims against live site and pinned official sources, and qualify cost, privacy, performance and receipt claims.
- Document measured, unavailable and unevaluated quality evidence; waveform units and fallback; conversion publication; and projectstore repair, cancellation and resume contracts. Correct the waveform result example to its actual model fields.
- Keep published-release identity separate from development changes. Research benchmarks remain local measurements with their corpus, optional-provider and validation limits recorded.

### Acknowledgements

- Thanks to [@guillaume-hestia-projekt](https://github.com/guillaume-hestia-projekt) for draft PRs [#577](https://github.com/KyaniteLabs/kinocut/pull/577), [#575](https://github.com/KyaniteLabs/kinocut/pull/575), [#573](https://github.com/KyaniteLabs/kinocut/pull/573), [#579](https://github.com/KyaniteLabs/kinocut/pull/579) and [#567](https://github.com/KyaniteLabs/kinocut/pull/567), whose reviewed fixes were adapted locally. These acknowledgements do not claim those draft PRs were merged.
- Thanks to [@guillaume-hestia-projekt](https://github.com/guillaume-hestia-projekt) for the 15-issue production-integrator batch of 2026-09-24 (reports #546–#560 with repro + root cause) and PRs #558/#559, which landed within 24 hours.

## 1.15.3 - 2026-09-25

### Publication record

- PyPI and npm publication of 1.15.3 verified on 2026-09-30; published compatibility shim `mcp-video==1.6.14` requires `kinocut==1.15.3`. The public surface remains 201 MCP tools / 173 CLI commands.
- Live site identity reports 1.15.3. GitHub's latest release entry remains 1.15.0; MCP Registry verification was unavailable. Changes listed under Unreleased are development changes beyond these published artifacts.

## 1.15.2 - 2026-09-24

### Added
- Verified sound mastering preserves stereo through the measured mastering chain ([#523](https://github.com/KyaniteLabs/kinocut/pull/523), [#525](https://github.com/KyaniteLabs/kinocut/pull/525), [#526](https://github.com/KyaniteLabs/kinocut/pull/526)); real caption speech is processed with distance profiles; four guarded local Revideo operations are exposed with rendered-format validation ([#508](https://github.com/KyaniteLabs/kinocut/pull/508)); `release-checkpoint` passes the MCP release gate through from the CLI. Surface grows to 201 MCP tools / 173 CLI commands.

### Changed
- `sound-qa-asr` (CLI, MCP, Python client) now requires the real recognition request (`--request-json` + `--project-root`); the legacy hash/duration demo that reported `verification_status=simulated` without recognizing audio is removed and fails closed ([#432](https://git.kyanitelabs.tech/KyaniteLabs/kinocut/pulls/432)).

### Fixed
- The MCP `initialize` handshake now reports the installed kinocut version in `serverInfo.version` instead of the underlying MCP SDK version, sourced from package metadata (single source of truth; adversarial audit F1).
- An output path that resolves to a path read as an input of the same operation is now rejected with a structured `invalid_output_path` guardrail error, so `output_path == input_path` can no longer silently destroy the source file (adversarial audit F2).
- Oversized caller-supplied values echoed in error messages are truncated, so a 100 KB invalid parameter no longer amplifies into a ~200 KB error reply (adversarial audit F4).
- Absolute trim-end handling now preserves the requested endpoint ([#493](https://github.com/KyaniteLabs/kinocut/pull/493)).
- Windows drive paths survive command parsing without losing their drive prefix ([#496](https://github.com/KyaniteLabs/kinocut/pull/496)).
- CLI tests capture UTF-8 output consistently across supported consoles ([#498](https://github.com/KyaniteLabs/kinocut/pull/498)).

### Docs
- SECURITY.md now states the write-path policy plainly: relative traversal/symlink/system targets are blocked, explicit absolute output writes are allowed by design, and outputs may not alias inputs of the same operation (adversarial audit F6).

### Acknowledgements
- Thanks to [@WohaibHasan](https://github.com/WohaibHasan) for contributing [#493](https://github.com/KyaniteLabs/kinocut/pull/493), [#496](https://github.com/KyaniteLabs/kinocut/pull/496), and [#498](https://github.com/KyaniteLabs/kinocut/pull/498).

## 1.15.1 - 2026-08-31

Maintenance release: registry ownership plus the object-matte streaming port.

### Changed
- **mcp-video shim 1.6.12:** the compatibility shim carries the registry ownership marker, and the legacy `io.github.KyaniteLabs/mcp-video` registry entry was republished so directory listings (Glama, PulseMCP) point at living metadata (#469).
- **Object-matte streaming decode:** the object-matte engine now streams decode with scratch-directory caps — bounded memory on large inputs — with matching human-gate and product docs (#414, port of #412).

### Docs
- Colima warm-land recipe for CI landings, and the pinned tip SHA recorded after the #414 port (#415, #416).

## 1.15.0 - 2026-08-19

### Added
- **doctor `mcp-server-import` check:** `kino doctor` now imports the MCP server tool tree as a required core check, so it can no longer report OK while `kino --mcp` cannot start (#449, surfaced by #445).

### Changed
- **Honest MCP startup failures:** `kino --mcp` keeps the "requires the 'mcp' package" hint only when the `mcp` distribution is genuinely absent; any other server-tree import failure now prints its real cause — filesystem paths redacted, markup-safe — with a non-zero exit (#448, the second half of #445).
- **Windows test portability:** shebang-executable test stubs (fake ffmpeg/ffprobe, c2patool) skip explicitly on Windows instead of erroring at collection (#456, #450 complete).
- **Doctor import paths are platform-stable:** `kino doctor` reports the kinocut import origin with forward slashes on every OS so diagnostics compare and grep identically across Windows and POSIX.
- **UTF-8 console output:** the CLI reconfigures stdout/stderr to UTF-8 with replacement, fixing a hard `EncodeError` crash of `kino --help` on legacy cp1252 Windows consoles (caught by the new Windows CI job on its first run).

### Added
- **First-class Windows support:** portable projectstore file locking (`fcntl`/`msvcrt`) by [@gerardoscaglia-creator](https://github.com/gerardoscaglia-creator) (#446, landed with credit) — `kino --mcp` is importable on Windows; the lock backends enforce a contention-only error contract (permanent errors raise promptly; only genuine contention waits or maps to `BlockingIOError`) verified by cross-platform contract tests (#451).
- **Windows CI smoke job:** `windows-latest` runs lint, server-tree import checks, `kino doctor`, and the focused public-surface suite on every code change — Windows breakage can no longer land silently (#452).

### Fixed
- **Windows filter-option paths:** both FFmpeg unescaping passes escape filter-option paths correctly on Windows ([#458](https://github.com/KyaniteLabs/kinocut/pull/458) by [@pedropaav-art](https://github.com/pedropaav-art), merged with credit — item and credit backfilled 2026-08-31; the fix shipped in this release).
- **doctor Python floor:** `kino doctor` marks Python < 3.11 found on PATH as not-OK, with the install hint now visible in text mode too ([#459](https://github.com/KyaniteLabs/kinocut/pull/459) by [@linhaixin45-cmyk](https://github.com/linhaixin45-cmyk), merged with credit — item and credit backfilled 2026-08-31; the fix shipped in this release).

### Compatibility
- `mcp-video==1.6.11` installs `kinocut==1.15.0`.
- Published surface stays **196 MCP tools / 167 CLI commands**.

### Acknowledgements
- [@gerardoscaglia-creator](https://github.com/gerardoscaglia-creator) filed the Windows MCP-mode investigation ([#445](https://github.com/KyaniteLabs/kinocut/issues/445)) — the root-cause traceback in it exposed both diagnostics gaps fixed above — and contributed the portable file-locking fix ([#446](https://github.com/KyaniteLabs/kinocut/pull/446), landed on master with credit). Every fix in this release traces to that report. Bug reports with reproduction steps are contributions; thank you.
- [@pedropaav-art](https://github.com/pedropaav-art) contributed the Windows filter-option path escaping fix ([#458](https://github.com/KyaniteLabs/kinocut/pull/458)), which shipped in this release (credit backfilled 2026-08-31). Thank you.
- [@linhaixin45-cmyk](https://github.com/linhaixin45-cmyk) contributed the doctor Python-version floor fix ([#459](https://github.com/KyaniteLabs/kinocut/pull/459)), which shipped in this release (credit backfilled 2026-08-31). Thank you.
- Kinocut's external community predates this release: betsmayank's merged Hyperframes no-TTY fix ([#361](https://github.com/KyaniteLabs/kinocut/pull/361)), austinwmson's `remotion_still` props report ([#306](https://github.com/KyaniteLabs/kinocut/issues/306)), ismailkattakath's self-host reference stack ([#432](https://github.com/KyaniteLabs/kinocut/issues/432)), and early PRs from Dodothereal and OyaAIProd. All of them shaped the product.

## 1.14.1 - 2026-08-13

### Fixed
- **GitHub Lint / pyright:** `_handle_cancellation` is `NoReturn` so `render_rescue` type-checks on the cancel path. No runtime behavior change.

### Compatibility
- `mcp-video==1.6.10` installs `kinocut==1.14.1`.
- Published surface stays **196 MCP tools / 167 CLI commands**.

## 1.14.0 - 2026-08-13

### Added
- **360 dual-cam assembly:** Any stitched equirect MP4 (Insta360, Ricoh Theta, GoPro MAX, DJI Osmo 360, …), not X4-only. `front_back` preset plus desk/table. Raw `.insv` / `.360` rejected by suffix. One ffprobe; no stitch. Operator guide: `docs/360_ASSEMBLY.md`.
- **360/perf committee top 10:** single-pass split/pip/switch `filter_complex`; sampled quality gate (`max_analyze_seconds`); lazy `mcp_video` (no star-import); SHA-256 path/mtime cache; merge `infos=` skip-reprobe; intermediate encode flags; doctor skips `npx --yes` unless Hyperframes is on PATH and runs command checks concurrently; batched 360 storyboard stills; lazy CLI handlers + doctor/info fast-path; lazy `mcp.types` on `Client.search_tools`.

### Changed
- **Lazy public import:** `import kinocut` no longer eagerly loads Client/engines (PEP 562). `from kinocut import Client` and `kinocut.Client is mcp_video.Client` still hold.
- **Ship-seam docs:** CLI/Client `repurpose` default `--min-score` 80 and `shorts-package --allow-fail` documented. MCP durable `video_repurpose` states that `min_score` is unused.
- **ROADMAP:** pre-1.13 archaeology moved to `docs/archive/roadmap-pre-1.13.md`.
- **360 docs pass:** operator guide plus NOW / SKILL / TOOLS / PYTHON_CLIENT / CLI / README / llms honesty (no 197th-tool claim).

### Compatibility
- `mcp-video==1.6.9` installs `kinocut==1.14.0`.
- Published surface stays **196 MCP tools / 167 CLI commands**. 360 assembly reuses `video_intent` / `video_review_decide` — it is not a 197th MCP tool.

## 1.13.4 - 2026-08-12

### Added
- **`video_cutfile_render` / `cutfile-render`:** public MCP + CLI surface for thin cutfile→workflow render (Track E).
- **`video_metric_qc` / `metric-qc`:** dedicated offline metric floor tool (Phase 3).
- **Edit session close + receipt:** `session_close` writes durable conversational receipts (Track E).
- **Phase 3/4/Track E formal GO suites** with real-media metric floor, mutation fail-closed apply, OTIO IR roundtrip, G004 synthetic phone-frame fixtures, MCPB production checklist.
- **Kinocut Video CI action** now emits metric-qc + optional cutfile-render receipts and a composite `video-ci.receipt.json`.

### Changed
- Published surface **196 MCP tools / 167 CLI commands**.
- Phase 3 Watching and Phase 4 Multipliers product gates marked **GO** with linked evidence (see `docs/status/PHASE_CHECKPOINTS.md`).
- Sound S14 live re-run on apple_silicon with honest `external_host_unavailable` for second class.

### Compatibility
- `mcp-video==1.6.8` installs `kinocut==1.13.4`.
- Mutations remain human-apply only (`human_apply_required` on silent apply).

## 1.13.3 - 2026-08-12

### Added

- **Cutfile thin library render:** `kinocut.te.render_cutfile` / `compile_cutfile_to_workflow` lower schema-valid cutfiles to the existing workflow engine (no new MCP/CLI surface; optional `DEF-cutfile-mcp`).
- **Golden-path timing harness:** `scripts/golden_path_timings.py` records cheap and full-path p50/p95 baselines (`docs/status/golden-path-timings.md`).

### Changed

- **Hyperframes ops size split:** Extracted helpers into `hyperframes_ops_helpers.py` so `hyperframes_ops` stays under the 800 LOC policy; architecture guardrail locks both modules.
- **Residual portfolio honesty:** ROADMAP / PHASE / HUMAN_GATES / DEFERRED ledger for agent vs human residuals; claim-ledger freeze rules documented.

### Fixed

- Cutfile v1 rejects `composite_layers` with a clear shape error; workflow specs use unique temp files to avoid concurrent overwrites.
- Ruff F541 in golden-path timings script (CI lint).

### Compatibility

- `pip install -U kinocut` to **1.13.3**. The `mcp-video` compatibility shim **1.6.7** installs `kinocut==1.13.3`.
- Published MCP/CLI counts remain **194 / 165** (no public surface expansion).
- Cutfile render is library-only until an explicit MCP/CLI claim.

## 1.13.2 - 2026-08-09

### Security

- **C2PA tool_path injection (CRITICAL):** Removed request-controlled `c2pa_tool_path` from the public MCP tool surface. The `c2patool` executable is now resolved exclusively from operator-controlled environment variables (`KINOCUT_C2PATOOL` / `MCP_VIDEO_C2PATOOL`).
- **C2PA signer_path injection (HIGH):** Removed request-controlled `c2pa_signer_path` from the public MCP tool surface. MCP signer configuration is server-side only.
- **DNS rebinding SSRF (HIGH):** HTTP downloads in `ai_engine/download.py` now connect only to addresses resolved and validated at connect time, closing a check-then-connect TOCTOU window that DNS rebinding could exploit to reach internal services; every redirect target is re-validated before following.
- **FFmpeg filter injection (HIGH):** Validated `style["size"]` interpolation in `engine_timeline.py` before passing to FFmpeg filter strings.
- **HLS path traversal (HIGH):** Added output-path containment check in `engine_hls.py` to prevent `playlist_name` escaping `output_dir`.
- **Symlink-swap race (HIGH):** `ffmpeg_helpers.py` now uses temp-file + atomic rename to close TOCTOU window on output paths.
- **Decompression bomb (HIGH):** `image_engine.py` enforces `MAX_IMAGE_PIXELS` ceiling (50 MP) before decoding.
- **Audio synthesis OOM (HIGH):** `audio_engine/synthesis.py` caps `MAX_SYNTHESIS_SAMPLES` (10 min @ 44.1 kHz stereo).
- **Predictable temp files (HIGH):** `server_tools_audio.py` uses exclusive per-request temp files instead of predictable `/tmp` names.
- **Batch output collision (HIGH):** `engine_batch.py` generates collision-resistant output names for same-named inputs from different directories.

### Fixed

- **Published MCP tool registration (regression):** Restored the full published MCP tool surface that regressed after the 1.13.1 module split, so every advertised tool registers and stays discoverable.
- **Hyperframes preview lifecycle:** Preview servers are now tracked in a registry, replace any preview already bound to the same port, register only after a successful startup, and are terminated (SIGTERM, escalating to SIGKILL) on exit or via explicit stop controls — preventing orphaned servers and leaked ports.
- **CLI JSON stderr warnings:** Structured JSON output stays clean so consumers parsing it are not broken by stray diagnostic noise on stderr (`server_app.py`).
- **Glitch shader typed errors:** Replaced raw `RuntimeError` in `engine_glitch_shader.py` with typed `MCPVideoError` codes (`missing_node`, `shader_render_failed`, `no_frames_extracted`, `too_many_frames`, `shader_no_output`).
- **signalstats failure-log leaks:** Redacted signalstats failure output in `quality_guardrails.py` so internal FFmpeg diagnostics are neither surfaced nor logged.

### Changed

- **Performance:** signalstats queries are batched into a single `ffprobe` pass; storyboard frames extract in a single FFmpeg pass; batch operations run on a bounded thread pool; audio-only inputs skip a redundant second `ffprobe`; and audio track mixing is vectorized with NumPy.
- **CI workflow:** Replaced `actions/checkout@v4` with authenticated manual `git clone` (Colima VM cannot reach `gitea.com`). FFmpeg matrix assets switched to `linuxarm64`. Lint routed to `light` label. Base image upgraded to `ubuntu:24.04` (Python 3.12).

### Compatibility

- **Breaking (security-driven):** The request-controlled `c2pa_tool_path` and `c2pa_signer_path` parameters are removed from the public MCP tool surface. The `c2patool` executable resolves from operator environment variables and signer configuration is server-side only; MCP callers that passed these parameters must move them to operator/server configuration.
- `pip install -U kinocut` to 1.13.2. The `mcp-video` compatibility shim **1.6.6** installs `kinocut==1.13.2`. The published surface remains **194 MCP tools / 165 CLI commands**.

## 1.13.1 - 2026-08-07

### Fixed

- **`add-audio --mix` amix normalization (issue #289):** `amix=inputs=2` applied FFmpeg's default `normalize=1`, scaling each input by 1/n (−6 dB for two tracks). Added `normalize=0` so both tracks sum at unity. Verified: base −21.1 dB → mixed −18.1 dB (3 dB louder, not 6 dB quieter).
- **GitHub Actions SHA bumps:** Ported Dependabot updates for `actions/checkout` (v7.0.1), `actions/setup-python` (v7.0.0), `actions/setup-node` (SHA bump), and `pypa/gh-action-pypi-publish` (SHA bump).

### Changed

- **Module split (WP-C):** Split `hyperframes_engine.py` (1302 → 629 LOC) and `workflow/executor.py` (1000 → 665 LOC) under the 800-LOC architecture ceiling. New modules: `hyperframes_ops.py` (794), `workflow/receipt.py` (391). PEP 562 `__getattr__` re-export preserves all existing import paths.
- **README:** Added dedicated Still / Image Editing section documenting the 8 image/still CLI commands, MCP tools, and Python client methods.

## 1.13.0 - 2026-08-07

### Added

- **Intent-verb surface (P2.5):** `video_intent` / `intent` routes ~10 semantic verbs to plans without silent media mutation.
- **B-roll proposals (P2.8):** `video_propose_broll` / `propose-broll` — human-reviewable only; never silent insert.
- **Caption translation ES-first (P2.9):** `video_translate_captions` / `translate-captions` + `video_language_coverage` honesty matrix (dub not claimed as available).
- **Watching guardrail floor (P3):** `video_review_run` / `review-run`, `video_review_decide` / `review-decide`, metric QC (blackdetect/LUFS), vision QC (graceful without VLM), narrative first-15s QC, `video_propose_mutations`.
- **Timeline IR validate/compile** via existing `kinocut.timeline_ir` + OTIO JSON bridge (`video_otio_export` / `video_otio_import`).
- **Phase-4 multipliers (plan-first):** generative spend-capped plan, review HTML surface, TTS dub plan (ES-first, non-executable until backend configured).
- **TE QoL / pillars:** `init`, `estimate`, `brand-kit`, `cutfile-validate`, publish-validate, hook-candidates, audiogram plan, punch-zoom plan, seek-frame, edit-session; `.github/actions/kinocut-video-ci`.
- Devcontainer, `Dockerfile.ci`, CI topology + MCPB gate docs, directory/launch/user program ops packs; community Funnel/OAuth deploy pointer.

### Changed

- Published surface grows to **194 MCP tools / 165 CLI commands** (from 169 / 145 in 1.12.0).
- Path validation hardened for caption translate, brand kit, and OTIO artifact writes.

### Security

- Subprocess metric probes use list argv + timeouts; spend caps fail closed for paid generative plans; b-roll/mutations remain human-apply only.

### Compatibility

- `pip install -U kinocut` to 1.13.0. The `mcp-video` compatibility shim **1.6.4** installs `kinocut==1.13.0`.
- **Not claimed:** live directory listings, first-10 real-user program completion, native signed MCPB public publish, or unbounded paid generation/TTS synthesis.

## 1.12.0 - 2026-08-07

### Added

- **Still/plate editor surface** across MCP, CLI, and Python client: `still_match` / `still-match`, `still_grade` / `still-grade`, `still_gate` / `still-gate`, `image_edit` / `image-edit`, and `still_package` / `still-package`.
- Package sequence match with one shared mean-RGB gain triple (no per-frame auto-WB; sources not overwritten).
- Ordered still grade (neutralize → match → optional 3D LUT last) with signal-mode near-extrema logging.
- Fail-closed cohesion gate (luma spread + shadow green/cyan) with contact sheet and named frame failures.
- `kino doctor` `still_plates` capability check; optional `kinocut[image]` stack documents Pillow + NumPy.
- Operator docs: [`docs/STILL_PLATES.md`](docs/STILL_PLATES.md).

### Changed

- Published surface grows to **169 MCP tools / 145 CLI commands** (from 161 / 140 in 1.11.x).
- `image-edit` intent is **audit metadata only** (`intent_policy=metadata_only`); v1 pixel path is establish mean-RGB match, not NL-driven generative edit.
- Pre-release honesty pass: no double exposure scale on match; signal-mode empty bands report null rather than 0.0.
- Runtime dependency pin: `mcp>=1.27.0,<2` so clean installs do not pull MCP Python SDK 2.x (which dropped `mcp.server.fastmcp`).

### Compatibility

- `pip install -U kinocut` to 1.12.0. The `mcp-video` compatibility shim **1.6.3** installs `kinocut==1.12.0` and forwards optional extras.
- **Not claimed:** NL intent as a pixel director, full color-science grade suite, native MCPB public publish, or post-release Phase 3–4/TE pillars.

## 1.11.1 - 2026-07-24

### Fixed

- Post-theme harden on the 1.11.0 sound public surface: every discovered operation has a real fail-closed invoke path; public results reject absolute host-path leakage; package/claims/distribution pins stay lockstep at 1.11.1.
- ProjectStore compatibility tests poll for `render.completed` after a resumed job succeeds (CI free-rider).

### Changed

- Published surface remains **161 MCP tools / 140 CLI commands** (no new tool family beyond 1.11.0).

### Compatibility

- `pip install -U kinocut` to 1.11.1. The `mcp-video` compatibility shim continues to install the matching Kinocut version.
- **Not claimed:** full-episode sound completion, protected-timeline kernel, native MCPB public publish, or G004 listening closure. G004 remains a human-only production claim gate for stream-shorts.

## 1.11.0 - 2026-07-24

### Added

- Thin `kinocut_sound` S12 public join across MCP, CLI, and Python client: `sound_capabilities` / `sound-capabilities`, `sound_plan_validate` / `sound-plan-validate`, `sound_voice_batch` / `sound-voice-batch`, `sound_mix_render` / `sound-mix-render`, `sound_qa_loudness` / `sound-qa-loudness`, and `sound_qa_asr` / `sound-qa-asr` (plus matching `kino sound <action>` namespaced aliases). Operators can discover and invoke a bounded local-first sound set without private imports.
- Public discovery stays aligned with invoke: no advertised sound operation raises unknown for a valid call.

### Changed

- Published surface grows to **161 MCP tools / 140 CLI commands** (from 155 / 134 in 1.10.x). Count tests, `CLIENT_METHOD_CONTRACTS`, and the thin `server.py` facade remain in lockstep.

### Compatibility

- `pip install -U kinocut` to 1.11.0. Does **not** claim full-episode sonic-world completion, kernel integration, or production stream-shorts listening (G004 remains human-open).

## 1.10.1 - 2026-07-24

### Fixed

- Stream-shorts package fails closed when draft video bytes diverge from the render-time content hash (`source_checksum_mismatch`), so operators cannot ship a swapped file under a trusted package path.
- Program ledger honesty free-rider: ROADMAP and post-1.10 status docs mark 1.9 policy engines and 1.10 shorts as publicized; open-loops manifest banner restates historical counts; G004 remains explicitly open.

### Changed

- Published surface remains **155 MCP tools / 134 CLI commands** (patch; no new public theme).

### Compatibility

- `pip install -U kinocut` to 1.10.1. Production stream-shorts acceptance still requires human listening / phone-frame review (G004).

## 1.10.0 - 2026-07-23

### Added

- Saved-plan stream-to-shorts stages across MCP, CLI, and Python client: `shorts_plan_show` / `shorts-plan-show`, `shorts_review` / `shorts-review`, `shorts_render` / `shorts-render`, and `shorts_package` / `shorts-package`. Operators can load a persisted plan, append fail-closed human review decisions, render platform drafts (YouTube Shorts / Instagram Reels) only after a current approve, and package local manifests without any network posting.
- Operator guide [`docs/STREAM_SHORTS.md`](docs/STREAM_SHORTS.md) and an honest acceptance-status proof under `docs/proofs/` (human listening remains an explicit gate for production claims).

### Changed

- Published surface grows to **155 MCP tools / 134 CLI commands** (from 150 / 129 in 1.9.0). Public claims, count tests, and the thin `server.py` facade remain in lockstep.
- Render and package stages require output roots under the plan `output_dir` (path containment).

### Compatibility

- `pip install -U kinocut` to 1.10.0. The `mcp-video` compatibility shim continues to install the matching Kinocut version; legacy `mcp_video` imports and env vars remain supported on the 1.10.x line.
- Stream-to-shorts is operator-available. Full production acceptance still requires human listening at edit boundaries and phone-frame visual review (see `docs/proofs/2026-07-24-stream-shorts-acceptance-status.md`).

## 1.9.0 - 2026-07-15

### Added

- Public MCP, CLI, and Python-client surfaces for eight release-artifact policy engines: `video_review_package`, `video_publish_gate`, `video_review_decision`, `video_learning_report`, `video_cost_ledger`, `video_recipe_capture`, `video_capabilities`, and `video_benchmark_run`. These expose the contract-first AI-video review, publish-gate, learning, cost, recipe, capability, and benchmark engines (previously internal records) to agents and operators across all three surfaces.

### Changed

- Published surface grew to **150 MCP tools / 129 CLI commands** (from 142 / 121 in 1.8.0). All parity invariants — count tests, public doc claims, the `CLIENT_METHOD_CONTRACTS` client registry, and the `server.py` thin-facade cap — were re-synced for the cutover.

## 1.8.0 - 2026-07-14

### Added

- Added the contract-first AI-video foundation: strict canonical records, append-only private project storage, immutable content-addressed ingest, unified media preflight, temporal evidence packages, deterministic defect findings, and fail-soft optional visual providers.
- Added governed AI-video review and salvage surfaces across MCP, Python, and CLI: exact-asset verdicts and acceptance evaluation, protected-element checks, audio-preserving body swap, and lineage-bound salvage derivatives that always require fresh review.
- Added loss-proof add-audio duration policies and authored ASS plus dimension-aware SRT/VTT subtitle rendering.
- Added public operating, status, provenance, verification, and parallel-execution documentation for the unfinished AI-video and `kinocut_sound` program.
- Added a path-based `skills/kinocut-repurpose` v1 skill, install notes, and a deterministic current-tools demo script for producing local short-clip repurpose packages without inventing commands or publishing externally.
- Optional C2PA provenance signing for final MP4 exports on the existing path-based `export` / `video_export` / `Client.export()` flow. Signing remains off by default and only reports `signed` after `c2patool` signs and a follow-up verification read succeeds.
- Added a staged Kinocut MCPB package (`mcpb/`) with a valid v0.4 manifest, Node stdio launcher, local build/validation script, user-facing install docs, and explicit release gates for bundled runtimes and runtime confinement.
- Added the fail-closed native MCPB builder foundation: strict digest-pinned runtime locks, bounded portable archive extraction, target-specific manifests, and a bundle-contained launcher. Native packages remain blocked from publication pending the documented FFmpeg provenance, licensing, and clean-machine gates.

### Changed

- Approved AI-video dispositions now require active exact human decisions with requirement-level evidence; analyzer output alone cannot create approval.
- Body-swap and salvage resolve verified stored source identities and reject stale, ambiguous, aliased, or protected inputs rather than trusting ambient paths.

### Fixed

- `hyperframes_init` no longer hangs when Kinocut runs as an MCP server. Project scaffolding now always invokes the Hyperframes CLI non-interactively and with `HYPERFRAMES_SKIP_SKILLS=1` (the CLI ignores the `--skip-skills` flag and otherwise runs a blocking network AI-skills check on `init`), and every Hyperframes subprocess is run with a closed stdin so a missing TTY can never block on an interactive prompt.

### Release preparation

### Fixed

- Public S14 benchmark receipts now use an explicit allowlist and exclude machine, processor, platform, notes, status, and unknown capability data.
- The staged MCPB identity and the `mcp-video` compatibility shim now align with Kinocut 1.8.0. Native MCPB bundles remain staged/local-only and are not published.
- Thanks to @betsmayank for the Hyperframes MCP no-TTY initialization fix (#361).

### Compatibility

- `mcp-video==1.6.2` is a metadata-only upgrade shim that installs `kinocut==1.8.0` and forwards every optional extra.

## 1.7.0 - 2026-07-10

### Added

- Kinocut is now the canonical Python distribution and import package, with `kino` and `kinocut` CLI commands alongside the preserved `mcp-video` command.
- The `kinocut` npm package provides a thin `uvx` launcher for the `kino` CLI, and the MCP Registry entry now publishes under the immutable `io.github.KyaniteLabs/kinocut` identity.
- The canonical `skills/kinocut` agent skill teaches both MCP and CLI workflows; `skills/mcp-video` remains as a compatibility pointer.

### Changed

- The project, repository links, documentation, package metadata, and public discovery surfaces now use the Kinocut name and `kinocut.dev` home.
- The implementation package moved from `mcp_video` to `kinocut`. New Python integrations should import from `kinocut`.
- Current documentation, examples, workflows, active plans, and research guidance now use canonical Kinocut names, paths, install commands, and the verified 135-tool/114-command surface. Dated evidence retains its historical identity with explicit snapshot notices.
- The documentation map separates current operating guidance from historical audits, proofs, and handoffs; local Markdown links and canonical naming are enforced by public-surface tests.

### Compatibility

- `mcp-video==1.6.1` is a metadata-only upgrade shim that installs `kinocut==1.7.0` and forwards every optional extra. Existing `mcp_video` imports, `mcp-video` commands, `MCP_VIDEO_*` environment variables, `~/.mcp-video` data, `mcp-video://` resource URIs, and receipt keys remain supported through at least Kinocut 1.8.x.
- Clean installs and in-place upgrades from `mcp-video==1.6.0` are exercised as release gates, including Python imports, all three CLI entry points, package metadata, and uninstall behavior.

### Fixed

- MCP Registry metadata now uses the registry-supported GitHub mirror URL, while Forgejo remains canonical everywhere else. The publish workflow also supports a registry-only recovery dispatch, so a downstream registry rejection can be repaired without attempting to re-upload an immutable PyPI release.
- The MCP stdio handshake now reports `kinocut` as the server name instead of the retired project name.
- Contribution, testing, licensing, design-standard, integration, workflow, and agent setup docs now match the current package layout and release behavior; the Remotion removal version is corrected to v1.3.1.

## 1.6.0 - 2026-07-10

### Fixed

- Audio-only normalization now uses an audio-aware output probe, so valid WAV results no longer fail with a misleading `No video stream found` error. Audio muxing continues to validate audio inputs without video-only warnings.
- Hyperframes commands normalize a project path once at command entry, preventing relative paths such as `hyperframes` from resolving as `hyperframes/hyperframes`.
- `audio-compose` now decodes supported non-legacy WAV containers, including `WAVE_FORMAT_EXTENSIBLE`, to canonical mono signed 16-bit PCM at the requested sample rate before mixing.
- Technical and design quality checks now report shared saturation and contrast metrics with explicit units and availability. `video-quality-check --fail-on-warning` exits nonzero whenever the returned result has `all_passed: false`.
- Rescue acceptance fixtures now encode rotation with stream metadata supported by the Bookworm CI image, so the push-only slow suite runs against its installed FFmpeg instead of failing during fixture creation.

### Added

- **Post-rescue planning capabilities** - eight matching MCP, CLI, and Python client
  surfaces now expose source-backed semantic timelines and local query, reviewable timeline
  edit plans, subject-aware visual transforms, evidence-gated restoration, source-backed
  composition, capability-gated creative autopilot, and explicit remote egress contracts.
  These calls plan or verify only: they do not render, download models, submit remote jobs,
  or silently broaden an approval. See `docs/POST_RESCUE_FEATURES.md`.

- **Rescue R1 extension contracts** - immutable, versioned policy profiles; separately
  hashed feature-intent envelopes; additive verifier and capability registries; and
  deterministic preview/approval bindings now let new editing features reuse the rescue
  safety kernel without changing rescue v1 plans, receipts, hashes, or behavior.
- **Dedicated video rescue pipeline** - three additive MCP tools
  (`video_rescue_plan`, `video_rescue_render`, `video_rescue_inspect`), CLI commands
  (`rescue-plan`, `rescue-render`, `rescue-inspect`), and Python client methods now diagnose
  one local video, classify repair candidates, render approved safe IDs, and inspect a
  verified rescue package. Every successful video rescue includes a master, universal
  sharing copy, hashed receipt, and optional caption/transcript sidecars or explicit
  unavailable reasons. See `docs/RESCUE.md`.
- **Rescue FFmpeg portability gate** - the pinned FFmpeg 6/7/8 CI matrix now exercises the
  public rescue plan/render/inspect path, MOV/WebM sharing copies, and reproducible render
  contracts in addition to compositor and workflow filtergraphs.
- **`composite_layers` workflow op** — the workflow engine's allowlist grows to **7 ops**;
  a step may now compose an ordered layer stack (`op: "composite_layers"`) without leaving
  the workflow's safety envelope. Layer sources are expressed as workflow `@refs`
  (`inputs.layers[].src` / `.mask` → `@sources.<id>` / `@work/<name>`), never as nested or
  raw paths (those fail closed with `unsafe_workflow_source`). Every layer source is
  resolved, workspace-confined, and hashed into the step's `input_hashes` (one sha256 per
  layer source), and the workflow layer synthesizes a workspace-confined nested spec that
  the vetted `composite_layers` engine consumes — so composite provenance matches every
  other op. The only tunable param is `canvas`; output uses the normal
  `@work`/`@outputs` binding + `output_hash`. This rides the existing `video_workflow_*`
  tools / `workflow-*` CLI (no new tool or command). See `docs/WORKFLOWS.md`.

### Safety

- Rescue is local-only, source-immutable, and timeline-locked. Plan/source/policy/dependency
  staleness and invalid approvals fail closed; cancellation never promotes output;
  verification failures are quarantined; resumable intermediates require matching hashes;
  and all promoted artifacts have receipt hashes and explicit verification metrics/units.
  Captions remain sidecars and rescue never downloads Whisper or invokes cloud processing.

### Compatibility

- Existing MCP, CLI, and Python APIs are unchanged. Whisper remains optional, the universal
  sharing copy is additive to the high-quality master, and intentional 24 fps delivery
  behavior elsewhere in MCP Video is unchanged.

### Security

- **Workflow artifact writes are confined to the spec's workspace root (R1)** — `--save-plan`,
  `--save-receipt`, and `--save-receipt-dir` now additionally require the resolved target to
  live UNDER the spec's workspace directory (the same realpath + `relative_to` confinement
  every declared source and output already obeys), on top of the existing
  traversal/symlink/system-dir/dotfile guard. A `.json` write that passed the media guard but
  pointed outside the workspace now fails closed with `unsafe_workflow_source`.
- **Out-of-workspace absolute paths redacted in workflow errors (R2)** — a wrapped engine
  fault whose message embeds an absolute home path (`/Users/<name>/…`, `/home/<name>/…`)
  outside the workspace is now redacted to `<redacted-path>` in both the raised
  `MCPVideoError` and the receipt's recorded step error, closing a residual path leak beyond
  the workspace-prefix strip.

### Added

- **Agent workflow engine** — a new `video_workflow_*` MCP tool family (`video_workflow_validate`, `video_workflow_plan`, `video_workflow_render`, `video_workflow_inspect`) plus flat CLI commands (`workflow-validate`, `workflow-plan`, `workflow-render`, `workflow-inspect`) and Python client parity (`Client.workflow_validate/plan/render/inspect`). An agent can define a multi-step local video job as a JSON spec (`schema_version: 1`), validate it cheaply, produce a no-render dry-run plan, render it with a provenance receipt, and inspect that receipt afterward. Steps are an ordered, backward-reference-only list over a fixed 6-op allowlist (`probe`, `trim`, `resize`, `convert`, `merge`, `add_text`), each backed by an existing vetted engine; unknown ops, forward/unknown `@refs`, and workspace-escaping paths fail closed with `MCPVideoError` codes.
- **Workflow resume, variants, and cleanup** — `video_workflow_render --resume <receipt>` continues a partially-completed job (spec-hash gated; a step is reused only when it is completed AND its output and input hashes still match); `variants[].overrides` emit N outputs from one source/step declaration; intermediates in the job's isolated `@work/` directory are cleaned on success, kept on failure, and `--keep-intermediates` overrides cleanup for inspection.
- **Compositor full-canvas blend modes** — `composite-layers` / `video_composite_layers` layers accept `blend` values `multiply`, `screen`, `overlay`, `darken`, `lighten`, applied full-canvas via the FFmpeg `blend` filter. Positioned/scaled/masked/timed blend is deferred and fails closed with the new `unsupported_blend_geometry` code; unknown modes fail closed with `unsupported_blend_mode`.
- **Compositor rotation and pivot** — layers accept `rotation` (degrees, transparent-fill) and a new `pivot` field (`center` default, plus the four corners) setting the rotation/placement reference point. The existing `anchor` position alias is unchanged. Unknown pivots and non-numeric rotation fail closed.
- `composite-layers` / `video_composite_layers` P2 supports transform sizing, timing windows, mask/matte alpha sources, dry-run layer plans, source/output hashes, and richer render receipts for agent review before publishing.
- `video_duck_audio`: mix background music under a video's voice with automatic sidechain ducking — the music dips during speech and recovers in pauses. Engine function `duck_audio` with validated `music_volume`, `threshold`, `ratio`, `attack`, and `release` parameters.
- `video_ai_color_grade` accepts `lut_path` for professional `.cube`/`.3dl` LUT files via FFmpeg `lut3d`, overriding style presets and reference matching.
- `video_convert` streams MCP progress notifications during long renders, so clients can show a live percentage instead of an apparently hung call.
- Spanish-language README section (`En español`) and bilingual EN/ES text for the most common errors (FFmpeg missing, file not found).
- New docs for the release surface: `docs/WORKFLOWS.md` (workflow engine), workflow + layer_plan receipt schemas in `docs/VIDEO_RECEIPT.md`, and a receipt-privacy scan test that fails on any home path, username-in-path, or secret-shaped token in committed docs/examples or freshly produced dry-run/render artifacts.

### Changed

- **`layer_plan` receipt bumped to `schema_version: 2`** (backward-readable, additive). It gains a `receipt_kind` discriminator (`"layer_plan"`), `transform.rotation`/`transform.pivot` fields, blend/rotation `features` flags, and an explicit `audio_policy: "dropped_video_only"` flag (composite output stays video-only this release; audio compositing is deferred, documented, and receipt-flagged rather than silent). `video_workflow_inspect` reads both new workflow receipts and legacy `receipt_kind`-less v1 layer_plan receipts by inferring the kind.
- Glitch tools (`glitch_rgb_shift`, `glitch_scanline_jitter`, `glitch_screen_tearing`, `glitch_vhs_tracking`, `glitch_macroblocking`, `glitch_datamoshing`, `glitch_cmyk_split`, `glitch_turbulent_displacement`) now return rich edit metadata in their MCP responses — `duration`, `resolution`, `size_mb`, and `elapsed_ms` — matching the envelope shape of all other edit tools. Previously these tools returned only `success` and `output_path`.

### Fixed

- The `composite-layers` layer-plan receipt now records `output_path` (and `resolved_src`/`mask`) relative to the spec directory whenever the file lives inside it, instead of emitting the resolved absolute path — a shared or committed receipt no longer leaks the user's home directory. Internal rendering still uses the resolved absolute location; only the receipt is relativized.
- Removed BasicPitch from declared optional extras and documented it as a manual integration so Dependabot can patch vulnerable TensorFlow/Keras/protobuf transitive dependencies instead of resolving an unsafe pinned stack.

### Security

- **Workflow param VALUE validation** — a step's `params` values are now type-checked against the backing engine's parameter types (not just names), so a string for an integer parameter (e.g. `width="20000"`, `size="24,drawtext=textfile=/etc/hosts"`) fails closed with `invalid_workflow_params` before any FFmpeg invocation. Engine sinks are independently hardened: `resize` rejects non-integer/oversize dimensions and `add_text` coerces `fontsize` through a numeric guard before filtergraph interpolation.
- **Workflow artifact write-path validation** — `--save-plan`, `--save-receipt`, and `--save-receipt-dir` now route through the same traversal/symlink/system-directory/sensitive-dotfile guard as media outputs and additionally refuse to overwrite any file that is not a `.json` artifact, closing an arbitrary out-of-workspace overwrite that previously only rejected null bytes.
- **Workflow resource caps** — a spec may declare at most 64 steps and 32 variants, and `resize` dimensions are bounded to 7680px; exceeding a cap fails closed.
- **`add_text` `font` excluded from workflow specs** — the path-typed `font` parameter (a filesystem existence oracle) is no longer tunable through a workflow op and fails closed as an unaccepted param; set fonts by calling `add_text` directly.
- Workflow steps now fail closed on ANY engine exception (not only `MCPVideoError`): an unexpected runtime fault is wrapped as `workflow_step_failed`, recorded on the receipt with a workspace-sanitized message, and left resumable; the Python client rejects a dict spec for render; batch variants that resolve to a colliding output path fail closed; and raw-relative input refs are re-confined to the workspace at execution time (closing a validate→execute symlink TOCTOU).

### Removed

- The opt-in anonymous analytics ping (`MCP_VIDEO_ANALYTICS=1`). The endpoint it posted to was never deployed or owned by the project, making the domain claimable by a third party — removed entirely rather than left as a silent no-op.
- `video_generate_music` and the MiniMax music API integration. A hosted, per-key music API does not belong in a local-first tool; background-music generation moves to a local open-source pipeline (planned: ACE-Step) with mcp-video handling the mixing via `video_duck_audio`.

## 1.5.2 - 2026-07-06

### Added

- Added `composite-layers` / `video_composite_layers` P1 for ordered image/video/solid layer stacks with normal alpha compositing, per-layer opacity, fixed x/y placement, and deterministic layer-plan receipts.
- Added Python client parity for `Client.composite_layers(...)`.

### Changed

- Routed Forgejo CI required jobs to the known-live `light` runner label so PR and post-merge checks do not wait on optional heavyweight runners.
- Aligned package metadata with the Forgejo repository as the canonical source while preserving MCP Registry identity.

### Fixed

- Guarded glitch shader ffprobe subprocess calls with timeout-aware error handling.
- Removed tracked local `.pi-lens` cache artifacts and scrubbed public local-infrastructure references from agent guidance files.
- Added release-hardening checks to prevent local path/cache leakage from returning.

## 1.5.1 - 2026-06-04

### Fixed

- Removed the unpublished `meltysynth` dependency from optional audio extras so Glama, uv, and package metadata validators can resolve the project.
- Updated the repository readiness audit after the intentionally removed `/explainer-video` npm Dependabot entry.

## 1.5.0 - 2026-06-04

### Added

- Added Video Receipt documentation for agent-created media review trails.
- Added receipt-backed confidence baseline workflow with quality report, release checkpoint, storyboard, thumbnail, and pending human-review status.
- Added local repurpose-package workflow for platform variants with manifest, review artifacts, checkpoints, and receipt output.
- Added confidence benchmark and adversarial certification scripts for local readiness proof.
- Added dated proof notes for fresh install confidence, public issue triage, agentic media readiness, and external feedback asks.

### Changed

- Hardened the explainer workflow into a 10-stage receipt-producing lane with transition audit records, audio normalization, quality report, and a real `min_score=50` release checkpoint.
- Updated workflow routing docs and golden workflow map around the confidence proof lanes.

### Fixed

- Removed the stale Dependabot `/explainer-video` npm configuration entry so dependency automation can run against real package paths.
- Made corrupted media probing fail as `InputFileError`, giving adversarial checks a clear invalid-input signal.
- Fixed the confidence benchmark so stale receipts cannot hide a failed workflow run.

## 1.4.1 - 2026-05-25

### Added

- Added preflight guardrails for high-risk video/audio edit paths:
  - `video_filter` warns and clamps out-of-range filter parameters.
  - `video_merge` warns on resolution/FPS/audio mismatches and rejects transitions longer than the shortest clip.
  - `video_add_audio` validates volume and warns on mix/timing risks.
  - `video_overlay`, `video_watermark`, and `video_chroma_key` validate opacity/similarity/blend/timing parameters.
  - `video_text_animated` validates color, start/duration, and warns on timing/overflow risks.
  - `video_layout_grid` and `video_split_screen` warn on clip-count, duration, FPS, and audio mismatches.
- Added tracked implementation plan at `docs/plans/2026-05-24-video-guardrails.md`.

### Changed

- Refreshed README, tool reference, landing page, roadmap, contribution guide, package metadata, and GitHub repository description for the current 119-tool guardrailed surface.

## 1.4.0 - 2026-05-09

### Added

- Expanded Hyperframes orchestration for the 0.5 surface: snapshots, inspection, metadata, catalog, website capture, local TTS, transcription, background removal, diagnostics, benchmarks, and richer render controls.
- Added local video repurposing helpers for dry-run manifests and platform-ready variants with thumbnails, storyboards, and optional release checkpoints.
- Real `analyze_video(include_colors=True)` color extraction — returns actual dominant colors instead of placeholder values.
- `video_info_detailed` now returns real dominant colors instead of `None`.

### Changed

- Refreshed README, MCP tool docs, Python client docs, AI discovery, and `llms.txt` so PUSHING CREATION, Hyperframes, and repurposing are described as the current operator paths without centering test-count messaging.
- Pipeline cleanup `OSError`s are now surfaced as warnings instead of being silently swallowed.

### Fixed

- Fixed green-cast video effects and 24-bit WAV handling in `effect_noise`, `video_overlay`, and audio effects.
- Fixed 24-bit WAV handling in `audio_compose`.
- Design quality probe now returns `None` on analysis failure instead of sentinel values (128 luma, 50 contrast) that produced perfect scores.
- Typography check adds an advisory issue when brightness analysis is unavailable.
- Reject unsupported Hyperframes render dimensions instead of silently accepting them.
- Report Hyperframes render artifacts correctly by output format, including `png-sequence` directories.
- Fail Hyperframes render-and-post/pipeline paths when render artifacts are missing.
- Reject unknown text animations instead of silently ignoring them.
- Reject empty animated text at engine and MCP/tool layers.
- Reject invalid layout/PIP choices at tool and engine boundaries.
- Validate mograph duration/fps/style and reject unknown progress style.
- Reject unknown animated text positions.
- Reject unknown watermark/overlay positions.
- Reject malformed timeline image overlay position dicts before input probing.
- Validate convert format/quality before probe/FFmpeg.
- Validate HLS qualities and segment duration before probe/FFmpeg.
- Reject unsupported `compare_quality` metrics instead of reporting meaningless `unknown`.
- Validate `video_batch` operation names before input path validation.
- Validate malformed subtitle entries/ranges before input path validation.
- `audio_compose()` rejects missing track files, empty tracks, non-dict entries, non-positive duration, and invalid volume.
- `audio_sequence()` rejects unknown/missing event types and unsupported tone waveforms.
- `audio_effects()` rejects unknown/missing effect types.
- `audio_preset()` rejects invalid pitch and intensity.
- `audio_synthesize(effects={...})` rejects unknown effect keys.

## 1.3.10 - 2026-05-07

### Fixed

- Improved `mcp-video doctor` guidance on Python 3.13+ so missing Real-ESRGAN/BasicSR reports explain the BasicSR build guard and point users to the OpenCV fallback or Python 3.11/3.12 for the Real-ESRGAN backend.

## 1.3.9 - 2026-05-06

### Fixed

- Fixed `mcp-video[all-ai]` and `mcp-video[upscale]` installs on Python 3.13 by guarding Real-ESRGAN/BasicSR dependencies behind the Python versions where BasicSR still builds, while keeping the OpenCV upscaling fallback installable.

## 1.3.8 - 2026-05-06

### Fixed

- Fixed AI scene-detection JSON output so perceptual-hash differences are serialized as standard JSON numbers.
- Added `torchcodec` to stem-separation extras and diagnostics so Demucs output works with current TorchAudio save behavior.

## 1.3.7 - 2026-05-06

### Fixed

- Fixed `search_tools()` / `Client.search_tools()` so discovery includes the full 91-tool MCP surface, including PUSHING CREATION, Hyperframes, audio, and AI tools.

## 1.3.6 - 2026-05-06

### Added

- Added PUSHING CREATION-compatible cinematic pre-production tools:
  - `video_project_create`
  - `style_pack_read`
  - `storyboard_read`
  - `shot_prompt_render`

### Changed

- Updated package, MCP registry metadata, README, `llms.txt`, and tool docs for the 91-tool cinematic creation surface.
- Toned down public launch copy so test coverage is supporting evidence rather than the main product message.

### Fixed

- Restored README readiness anchors required by the repository audit.

## 1.3.1 - 2026-05-03

### Security

- Fixed command injection risk in `engine_stabilize.py` — vectors file path now validated as absolute.
- Enabled SSL certificate verification for AI model downloads in `ai_engine/upscale.py`.
- Redacted full filesystem paths from stabilization error messages.

### Fixed

- Added proper AI operation timeout (3600s) for demucs/whisper — prevents premature kills on long videos.
- Increased FFmpeg stderr buffer from 1MB to 10MB — fixes truncated progress for long-running operations.
- Fixed temp file leak in typewriter text effect — cleanup now happens even on write failure.
- Added `OSError` handling in hyperframes for file size race conditions.
- Added pitch shift semitones range validation (-48 to +48) — prevents FFmpeg filter chain overflow.
- Capped pixel count in color extraction (50K max) — prevents memory exhaustion on large images.
- Added try-finally cleanup for Whisper temp WAV files.
- Added bitrate/size range validation in probe before integer conversion.
- Added 1MB JSON size limit in CLI argument parser.
- Added `threading.Lock` for thread-safe probe cache.
- Centralized all timeout constants in `limits.py`.

### Changed

- Standardized tool count to **87 MCP tools** across all documentation and metadata files.
- Removed duplicate Hyperframes Integration section from README.
- Removed duplicate architecture entry from README.
- Documented `video_cleanup` tool in TOOLS.md.
- Updated test count in TESTING.md.
- Marked shipped v1.3.0 features as completed in ROADMAP.md.
- Updated server.json version to 1.3.1.

### Removed

- **Remotion integration completely removed.** All Remotion MCP tools, CLI commands, client methods, engine modules, and tests have been deleted. The project now uses Hyperframes (HTML-native, Apache 2.0) as its sole code-based video creation engine.
  - Deleted: `mcp_video/remotion_engine.py`, `mcp_video/remotion_models.py`, `mcp_video/server_tools_remotion.py`, `mcp_video/client/remotion.py`, `mcp_video/cli/handlers_remotion.py`, `mcp_video/cli/parser/remotion.py`, `tests/test_remotion_engine.py`, `tests/test_remotion_deprecation.py`
  - Removed `RemotionNotFoundError`, `RemotionProjectError`, `RemotionRenderError` from `errors.py`
  - Removed `VALID_REMOTION_TEMPLATES` from `validation.py`
  - Removed Remotion category from `doctor.py` checks
  - Updated `test_public_surface.py`: 87 MCP tools (was 93), 88 CLI commands (was 94)
  - Removed `remotion` optional dependency, pytest marker, and keyword from `pyproject.toml`
  - Removed Remotion CI smoke test job
  - Updated all documentation to remove Remotion references

### Design

- Redesigned landing page: Space Grotesk + DM Sans typography, orange/teal video-editing palette.
- Fixed broken mobile menu with proper responsive CSS.
- Added inline SVG favicon, ARIA labels, skip-to-content link.
- Improved hero headline: "87 Video Tools. Zero Cloud Costs."
- Added Organization schema markup for better SEO.
- Optimized font loading with preconnect hints.

## 1.3.0 - 2026-04-28

### Added

- **Crop by percentage** — `crop()` now accepts `crop_percent` (e.g. `crop_percent=50` for a center 50% crop). Alternative to explicit `width` + `height`.
- **Orientation-aware metadata** — `VideoInfo` now exposes `rotation`, `display_width`, `display_height`, and `display_resolution`. ffprobe `side_data_list` is parsed for rotation metadata.
- **Audio waveform text representation** — `WaveformResult.text` returns an ASCII art waveform for agent-friendly display.
- **Frame-accurate seeking** — `trim()` gains `accurate=True` for output-seeking (slower, frame-perfect) vs the default fast input-seeking.
- **Pipeline output cleanup** — `Client.pipeline()` gains `cleanup=True` to auto-remove intermediate files after chaining.
- **Structured logging** — New `--verbose` / `-v` CLI flag enables DEBUG logging to stderr.
- **Template preview** — `preview_template()` returns operations list + estimated output before rendering a timeline template.
- **Custom font upload** — `font_manager.py` downloads and caches Google Fonts by name for use in text overlays.
- **Usage analytics** — `analytics.py` sends an optional anonymous ping on server startup. Disable with `MCP_VIDEO_ANALYTICS=0`.
- **HLS/DASH streaming** — `hls_segment()` segments video into HTTP Live Streaming format with multi-quality variants.
- **Advanced codecs** — `convert()` now supports `hevc` (H.265), `av1`, and `prores` output formats.
- **Advanced masking** — New `luma_key()` (brightness-based masking) and `shape_mask()` (circle, rounded_rect, oval) tools.
- **Smarter GIF output** — Quality-based fps scaling (10/12/15/20), Bayer dithering, and 128-color palette generation.

### Changed

- **Merge auto-normalize** now handles fps mismatches, audio sample rate mismatches, and rotation-aware display dimensions during normalization.
- **Remotion deprecation upgraded** from `DeprecationWarning` to `FutureWarning` for v1.3.0 timeline.
- Public tool count updated from 90 to **87** unique MCP tools.

### Fixed

- `convert()` vs `export_video()` docstrings clarified to distinguish format changes from quality-tuned delivery.

## 1.2.6 - 2026-04-27

### Changed

- Bumped version to 1.2.6 (1.2.5 tag already existed).

## 1.2.5 - 2026-04-27

### Added

- **Hyperframes integration** — 8 new MCP tools, Python client methods, and CLI commands for HTML-native video creation:
  - `hyperframes_init` — scaffold new projects (blank, warm-grain, swiss-grid templates)
  - `hyperframes_render` — render compositions to MP4/WebM/MOV
  - `hyperframes_still` — render single frames via snapshot
  - `hyperframes_compositions` — list compositions in a project
  - `hyperframes_preview` — launch live preview studio
  - `hyperframes_validate` — validate project structure and run lint
  - `hyperframes_add_block` — install blocks from the Hyperframes catalog
  - `hyperframes_to_mcpvideo` — render then post-process with mcp-video in one step
- Full test suite for Hyperframes engine: 54 unit + integration tests in `tests/test_hyperframes_engine.py`.
- `sample_hyperframes_project` pytest fixture.

### Changed

- **Remotion is deprecated.** All Remotion MCP tools, client methods, and CLI commands now emit `DeprecationWarning`. Remotion will be removed in a future major version. Migrate to Hyperframes (Apache 2.0) or Revideo (MIT).
- Public tool count updated from 82 to 90 unique MCP tools.
- `mcp_video/client/remotion.py` — all methods now warn on usage.

### Fixed

- `hyperframes_engine.validate()` no longer raises `HyperframesProjectError` when no HTML entry point is found; it correctly reports the issue in the validation result.

## 1.2.4 - 2026-04-22

### Added
- `Client.subtitles_styled()` alias for `text_subtitles()` to match MCP tool rename.
- Runnable `workflow.py` for `02-podcast-clip` (6 stages).
- Runnable `workflow.py` for `03-explainer-video` (7 stages, client-only, no raw FFmpeg).

### Changed
- Documentation updated for `search_tools`, `workflows/`, and ICM alignment.
- `workflows/01-social-media-clip/workflow.py` fixed client arg names.

## 1.2.3 - 2026-04-22

### Changed

- Consolidated duplicate tools: removed `video_blur`, `video_color_grade`, and `video_extract_frame` as standalone tools. Functionality preserved through `video_filter` and `video_thumbnail`.
- Renamed `video_text_subtitles` to `video_subtitles_styled` for clearer naming.
- Added `search_tools` meta-tool for fast tool discovery by keyword.
- Updated public tool count from 83 to 81 unique tools.
- Reorganized docs/TOOLS.md into 12 functional categories.

### Fixed

- Image analysis tools (`image_extract_colors`, `image_generate_palette`, `image_analyze_product`) now accept video input by auto-extracting a representative frame.

### Added

- Added ICM-style `workflows/` directory with 3 production-ready pipelines: social-media-clip, podcast-clip, and explainer-video.
- Added `CLAUDE.md` and `workflows/CONTEXT.md` for agent context routing.

## 1.2.2 - 2026-04-21

### Added

- Added GitHub Discussions templates, CODEOWNERS, maintainer/governance docs, and Dependabot configuration.
- Added `llms.txt`, `robots.txt`, `sitemap.xml`, and `server.json` for search, AI-agent discovery, and MCP Registry readiness.
- Added `docs/AI_AGENT_DISCOVERY.md` and an adversarial remediation plan.
- Added `_validate_output_path()` and rolled it out across all engines for safer output directory handling.
- Added client-side validation and return type annotations for improved API contract consistency.
- Added current edge-case audit document (`docs/CURRENT_EDGE_CASE_AUDIT_2026-04-21.md`).

### Changed

- Updated public tool count messaging from 82 to the current 83 MCP tools.
- Updated the landing page with crawl metadata and structured software/source metadata.
- Normalized root metadata links to the canonical repository URL.
- Replaced the grey social preview image with generated media artwork.

### Security

- Fixed TOCTOU race conditions and sanitized numeric values in FFmpeg filters.
- Hardened AI engine resource guards for scene detection, spatial audio, stem separation, transcription, and upscaling.
- Hardened direct download paths with timeout and size limits.
- Closed top-priority audit validation gaps across engine boundaries.
- Fixed design quality security and SRT format safety issues.

### Fixed

- Added startup validation to `remotion_engine.studio()` to catch immediate process crashes.

## 1.2.1 - 2026-04-13

### Changed

- Prepared the 1.2.1 package metadata and public badge.
- Improved runtime error contracts and diagnostics.
- Repaired repository trust rails for deploys, packages, tests, and AI extras.

### Fixed

- Aligned `mcp_video.__version__` with the package version in `pyproject.toml`.
- Moved optional dependency metadata out of Ruff configuration.
- Centralized chroma-key color validation for safer FFmpeg filter construction.

## 1.2.0 - 2026-03-31

### Added

- Published the 1.2.0 package release.
- Documented the broad MCP, CLI, Python client, FFmpeg, Remotion, image, audio, AI, and quality-guardrail surface.
