# KinoCut voice editing — V01 frozen contract (v1.0)

**Status:** FROZEN for V02/V03/V04 implementation planning — 2026-12-22, Product (KLH-279 V01). Changes after this version are versioned (v1.1, …) and recorded before any qualification run; a weaker tier never receives an easier contract.
**Source of truth (verbatim, not restated here):** spec document `kinocut-voice-editing-specification-and-local-model-challenge-6f00ed1da9ef` v1.0 (17 Oct 2026) — local copy `$WS/linear/spec_document.md` sha256 `58ef72cb…`; Linear KLH-278 (epic) / KLH-279 (V01) / KLH-280…286.
**Repository baseline:** spec pins `939aecc96e71` (12 Oct, v1.16.1-29). Canonical head at freeze: **`d9fa166bf677f6e29ede45be929c493094c7580e`** = tag `v2.4.0` (`8e3e05f8f49d`) + 5 post-publish cutover commits; 465 commits / 1,032 files after the pinned baseline. Installed engine used for measurements: `kinocut 2.4.0` (uv tool). `[MEASURED: $WS/api_inventory.txt, $WS/host_inventory.json]`
The local factory checkout of this repository is 264 commits behind on `master` (caa8b86b, v2.0.1-64); Engineering worktrees must branch from `d9fa166b`, not from that checkout's master.

This contract binds the kernel, adapters and verifier. Where it names a file, that path exists at `d9fa166b` unless marked **(new)**.

---

## 1. Scope frozen for v1 (V01.2)

One imported clip with its existing audio; **zero or one active contiguous removal range** in original-source time; boundary adjustment; before/after preview; undo; redo; status/help; one export per command. English commands. Deferred (and therefore *refused with explanation*, never silently substituted): multiple clips, multiple independent removals, semantic selection ("remove when the dog enters"), music/mixing, generated media, collaboration, publishing, eyes-free navigation, all-tool voice coverage.

**Qualified media profile** (accept as-is or name the unsupported property *before* mutation): MP4, 15–60 s, H.264 8-bit SDR, CFR 24/25/30, displayed 1920×1080 or 1080×1920 (rotation metadata honoured), one AAC stream 48 kHz mono/stereo. Outside: VFR, HDR, other frame rates, extra/missing audio, corrupt input, longer clips → `validation_error` with a specific `unsupported_property` code; no silent normalisation.

## 2. Decisions (Product, recorded here as the card-of-record for V01)

| # | Decision | Rationale / evidence |
| -- | -- | -- |
| D1 | **Time is rational and frame-indexed.** Every range is half-open `[start_frame, end_frame)` in **source frame indices** (ints) at the source frame rate (`Fraction`, e.g. 24/1). Spoken seconds → frame: `k = ceil(t·fps − ½)` (nearest boundary; ties → earlier). Snap endpoints independently; validate `0 ≤ start < end ≤ N` and `≥ 1` retained frame. Engine float seconds are *derived* (`frame/fps`), never authored. | Spec F03; F-V01-4 (`%.6f` hazard). |
| D2 | **Operation set is closed and typed** (§4). The model proposes; the controller validates; the kernel executes. No shell, no filter graphs, no raw FFmpeg from the model. | Spec §5 "Model limits"; `route_intent`/`IntentPlan` already closed (`intent/router.py`). |
| D3 | **Source in-point for the kernel is `trim_start`/`trim_end`** (v2.4.0 `TimelineClip`). `start` is ignored by the video path and MUST NOT be emitted by any adapter; unknown fields are rejected (`unknown_field`). | F-V01-2. |
| D4 | **Revision = kernel revision** (`projectstore/edit_projects.append_revision`, ids never move backward); undo/redo create new revisions via recorded operations; redo branch cleared on a new edit. | Spec F05; API inventory. |
| D5 | **Removal compiles through the existing durable path**: `disfluency_cuts.compile_disfluency_cut_plan → apply/submit_disfluency_cut_job` (ranges inverted to keep-segments, workflow spec, render job), **not** a parallel media engine. Frame-indexed ranges are added to the plan descriptor (schema bump, §6). | Spec §5 "Existing components to reuse"; `projectstore/disfluency_cuts.py` docstring "Explicit review and durable compilation". |
| D6 | **Jobs, cancellation, recovery = `render_jobs`** (`submit/get/status/cancel/resume/terminate/start/reconcile_render_jobs`, leases, stop observers). Exposed states map 1:1 to F08: queued, running, cancellation_requested, canceled, completed, failed, reconciliation_needed. | Spec F08; API inventory. |
| D7 | **Publication and receipts = `publication/*`** (staged writers, `durable_receipt_ownership`, ledger, `output_operation(overwrite=False)` default) + a new **`ExportReceipt`** record (§7) that binds source identity, revision, output profile, preview identity and output sha256. Human acceptance stays a separate `ReviewDecision` (actor `human`) against the output sha256; a spoken "export" never sets acceptance. | Spec F07; `contracts/review.ReviewDecision.actor = Literal["human"]`. |
| D8 | **Capability discovery = `CapabilityReport`/`NextAction`** (`contracts/capability.py`), extended with `voice_session` capability: microphone, ASR, TTS, preview, model execution location, offline readiness, resource limits. Adapters surface it verbatim; unsupported → fail clearly. | Spec F09; `video-capabilities` measured output. |
| D9 | **Model limits**: ≤ 4,096 input tokens / ≤ 1,024 generated tokens per interpretation (reasoning counted where exposed); ≤ 13 allowlisted operations; one repair attempt per turn consuming the retry allowance; schema-constrained output where supported; independent validation always. | Spec §5 "Model limits". |
| D10 | **Output profile (frozen)**: H.264 `libx264`, CRF 23, preset `slow`, ≤ 1080p (`QUALITY_PRESETS["high"]`), `yuv420p`, CFR = source fps, displayed dims = source (rotation normalised), AAC **128 kbps** 48 kHz, channels = source, `+faststart`. Preview profile: CRF 35, `ultrafast`, 1/4 scale (`min 320×240`), same timing/audio. Phone preset: frozen in V08, same timing/content/quality requirements. | `models.QUALITY_PRESETS`, `PREVIEW_PRESETS`, `defaults.DEFAULT_AUDIO_BITRATE` measured. |
| D11 | **Text/routing benchmark ≠ voice acceptance.** The kinocut-router eval (fleet `cap-fail` fixture `kinocut-router-d1-2b.json`, KLH-371 "forgive malformed calls", KLH-376 "1.16.5 vs 2.0 across three models") measures *text tool-selection* on CLI/MCP. Voice acceptance is a spoken episode end-to-end through the controller with ASR. Routing fixtures may seed dev episodes only; no routing score counts toward the 114/120 gates. | Spec §7; KLH-371/376 Done, KLH-14 Canceled `[MEASURED: $WS/linear/issues_context.json]`. |
| D12 | **Adapters** (`kinocut/server_tools_conversation.py`, `cli/handlers_conversation.py`, `client/conversation.py`, `web/voice/`) are thin: same controller, same receipts; desktop web service binds loopback with per-session token + origin check. | Spec F09; `contracts/adapter.validate_record/parse_record_json` for wire parsing. |

## 3. State and identities (F01, F05)

**SourceIdentity** = `sha256(bytes)` ‖ media fingerprint {width, height, fps (num/den), frame_count, vcodec, pix_fmt, acodec, sample_rate, channels, rotation}. Changed/missing/replaced bytes invalidate every dependent operation (`source_changed`).
**Session**: `session_id` (caller), `epoch` (monotonic per interpretive turn; corrective/replacement turns advance it; stop-talking/status/help do not), `revision_id` (kernel), `command_id` (caller-generated, unique per session), `payload_digest = sha256(canonical JSON)`.
**Cut identity**: stable through adjustment and undo/redo; a different removal after undo gets a new id and the next label (`Cut Two`); `Cut One` is never recycled; at most one active.
**SessionSnapshot** (authoritative, outside the model transcript): source identity, current revision, active cut {id, label, [start_frame, end_frame)} | none, undo/redo availability, selection, active clarification, preview {artifact identity, bound revision, state current|stale}, running jobs, allowed operations.

Mutation sequencing: one project mutation commits at a time (`_append_transaction`); rendering may run concurrently against a pinned revision. Duplicate delivery of the same `command_id` + same payload → the recorded outcome, no second mutation; same `command_id` + different payload → `command_id_reuse`. Expected base revision ≠ current → `stale_revision`. Epoch superseded → `superseded_epoch` (cannot commit). Crash between the durable command record and the revision update → reconciled from the journal on recovery (`reconcile_render_jobs` + command journal).

## 4. Operation set (closed) and turn outcomes

Allowlisted proposals (model may emit, controller validates): `set_removal{range}`, `adjust_removal{cut_ref, start?|end?}`, `clear_removal{cut_ref}`, `request_preview{domain: original|edited, around: cut|range}`, `export{}` (binds current revision).
Deterministic control verbs (parser resolves when unambiguous; else clarify): `undo`, `redo`, `stop_talking`, `stop_playback`, `cancel_export{job}`, `cancel{target}` (ask if >1 activity), `use_original_times` / `use_edited_times`, `help`.
TurnOutcome ∈ {proposal, clarification, control_result, unsupported|error}. Clarification cap: ≤ 2 per ambiguous request, ≤ 3 per episode; on unresolved ambiguity retain last committed state and offer a reformulation. A safe stop is correct fault behaviour but a failed episode.

Edited-video times are mapped against the revision named when the turn is accepted; the cut junction has two source boundaries → clarify when ambiguous; a mapping that would create two removals is refused with the offer to adjust or undo.

## 5. References and time mapping (F03, F04)

`that cut` → the single active cut. `this bit` → explicit selection bound to a revision or clarification. Playback never changes the default domain (original). Uncertain numerals ("two/to"), conflicting instructions, stale context → focused question before mutation; model self-confidence is never sufficient.

## 6. Kernel extension points (files at `d9fa166b`)

| Contract need | Existing | Extension (owner) |
| -- | -- | -- |
| Revisions, undo | `projectstore/edit_projects.py` (`append_revision`, `undo`, `fork_revision`, `diff_revisions`) | redo semantics, replayable descriptors + before/after snapshots, command journal with payload dedup, crash reconciliation — `projectstore/conversation.py` **(new)** (V02) |
| Removal compiler | `projectstore/disfluency_cuts.py` (`compile_disfluency_cut_plan`, `_invert_ranges`, `apply…`, `submit_disfluency_cut_job`), `projectstore/compat.py` (`_keep_segments` → `synthesize_workflow_spec`) | frame-indexed half-open ranges in the plan descriptor; join through a timestamp-normalised path (F-V01-1) — `conversation/compiler.py` **(new)** (V02) |
| Timeline/render | `timeline_ir/schema.py` (`RationalTime`, `IRNode.kind` clip/merge/…), `timeline_ir/compiler.py` (`compile_ir_to_dag`, `ir_identity`) | keep rational timing; no parallel engine (V02) |
| Jobs | `projectstore/render_jobs.py`, `render_control.py`, `render_runner.py` | map states to F08; cancellation outcomes across publication boundary (V04) |
| Events | `projectstore/events.py` (`append_event`, `poll_for_consumer`, `ack_events`) | spoken status driven from events (V03) |
| Preview | `engine_preview.preview`, `review_card.py` (`render_review_card`, contact sheet) | revision-bound preview manifests; stale marking — `conversation/previews.py` **(new)** (V04) |
| Export/publication | `publication/*` (`output_operation`, `open_staged_writer`, `durable_receipt_ownership`, ledger), `engine_export.export_video` | export authorization bound to (source, revision, profile, preview id); `ExportReceipt`; reconciliation — `conversation/exports.py` **(new)** (V04) |
| Receipt identity | `contracts/receipt_ai_video.AiVideoReceiptSection` v1 (`OrderedInput.in_point/out_point`, `Transformation`, `PreservationProof`, `approval_state_id`) | `ExportReceipt` adds frame-indexed ranges, revision id, profile version, objective-check results (V04) |
| Review/acceptance | `contracts/review.py` (`ReviewDecision` human-only, `ApprovalState`, `IntegrityResult`), `contracts/acceptance.py` | unchanged semantics; acceptance recorded against output sha256 (V04) |
| Capability | `contracts/capability.py` (`CapabilityReport`, `NextAction`) | `voice_session` capability record (V03) |
| Direction parsing | `direct/parser.py` (`parse_direction`, `_TIME`, `_WORDS`), `direct/planner.py` (`ALLOWED_TOOLS`, `Plan`), `direct/executor.py` | conversational layer above it: proposals for interior removal, clarification/epoch semantics — `conversation/controller.py`, `context.py`, `time_ranges.py`, `contracts/conversation.py` **(new)** (V02/V03) |
| Voice I/O | none | `voice/providers.py`, `voice/session.py`, `voice/desktop_service.py`, `runtime/protocol.py` **(new)** (V03) |

## 7. `ExportReceipt` v1 (fields; frozen)

`contract_version: 1`, `job_id`, `source_identity`, `revision_id`, `output_profile_version: "v1.0-1080p-crf23-aac128"`, `preview_identity | null` (attached when ready, never invented), `retained_ranges_frames: [[s,e),…]]`, `output_sha256`, `output_frames`, `output_duration_frames`, `objective_checks: {decode_ok, dims_ok, cfr_ok, boundaries_within_1_frame, sync_within_1_frame, stream_policy_ok}`, `publication_state ∈ {staged, verifying, published, reconciliation_needed}`, `started_at/finished_at (fleet-time)`, `model_execution_location`, `warnings`. Human acceptance is a separate `ReviewDecision` referencing `output_sha256`.

## 8. Acceptance invariants (the verifier judges these; thresholds from spec §7, unchanged)

I1 Joint success ≥ 114/120 per tier (workflow + objective checks + editorial). I2 Integrity: zero source overwrites, duplicate commits, unauthorized/stale exports, fabricated completion or human acceptance, hidden external execution. I3 Clarification caps. I4 Retry: ≤1 per failed operation, ≤2 per episode, reconciliation first. I5 12 scope-boundary cases explain + preserve state. I6 50 fault cases + 10,000 seeded sequences preserve named invariants. I7 Every completed export passes all objective checks (full decode; format/dims/orientation; stream policy; retained intervals and ordering; duration within one output frame; cut boundaries within one source frame; A/V sync ≤ 1 output frame). I8 Editorial ≥ 114/120 and paired 40-clip lower-bound > −0.25. I9 Latency: cold ≤45 s desktop/≤60 s phone; warm response p95 ≤3/≤5 s; preview p95 ≤10/≤15 s; export residual p95 ≤ 0; per-episode deadlines 15/20 s interpretation, 30/45 s preview, 4×dur+30 s / 8×dur+60 s export. I10 Offline claim requires network + process evidence.

**Frame-ID gate (V01 addition, binds V02 and V04):** on the fixture `$WS/fixture/fixture_landscape_1080p24.mp4` (sha256 `134f0376…`, 16 s/24 fps/384 frames, fixed GOP 48, bit-cell ids), cuts [53,77) and [54,78) must each decode (CFR) to exactly 360 frames with ids `0..52,77..383` / `0..53,78..383`, audio-onset within 1 frame, source digest unchanged. Current engine: **FAILS** on the head duplicate (F-V01-1); seam correct.

## 9. Model-side contract

Model sees: relevant snapshot slice, final user turn, ≤ 4 turns of bounded context, the operation schema. EditProposal carries operation, typed args, time domain, source identity, base revision, turn ref — the controller assigns command/job ids and never trusts a model-supplied revision or receipt. Prompts, menus, quantisation and provider formatting may differ per candidate if disclosed and frozen; core meanings, thresholds and truthfulness rules are identical; no undisclosed larger planner.

## 10. Separation statement (for every later report)

Text/routing benchmark numbers (router fixtures, KLH-371/376-style) are **diagnostic**; they never enter I1, I7, I8. Voice acceptance numbers come only from spoken episodes through the controller on the sealed cohorts (VERIFIER_PROTOCOL_v1.0.md).
