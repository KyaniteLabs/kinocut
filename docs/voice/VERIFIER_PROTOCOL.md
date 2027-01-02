# V01 verifier protocol (v1.0) — independent, blinded, sealed

**Owner of independence:** the verifier is not the implementer. Technical measurement (this harness) ≠ editorial assessment (two blinded human editors + adjudicator) ≠ final-artifact acceptance (human `ReviewDecision`). Org-Health/Liam holds the measurement duty (T02); Product never measures its own battery agreement. No paid code-review bots; authorized human reviewers only. `[source: spec §7 "Evaluation assets and ownership"]`

## 1. Assets and who controls them

| Asset | Size | Control | Purpose |
| -- | -- | -- | -- |
| Dev suite D | 60 episodes / 20 clips | implementers | tuning; never gated |
| Q-cloud | 120 episodes / 40 clips (3/clip) | **verifier, sealed** | C0 gate |
| Q-24B | 120 / 40 fresh clips | verifier, sealed | L24 gate |
| Q-2.6B | 120 / 40 fresh clips | verifier, sealed | L2.6 gate |
| Paired subset | 40 clips (one balanced episode per clip), chosen by the verifier **before any run** | verifier | C0 replay vs local tier |
| Q-phone | 120 / 40 fresh clips + 40 paired C0 | verifier, sealed | P2.6 stretch (nonblocking) |
| Scope boundary S | 12 cases | verifier | correct refusals; never in the success numerator |
| Fault injection F | 50 cases | verifier + implementation ticket | release gate; run when affected behaviour changes |
| Protocol sequences P | 10,000 seeded | verifier (seed), generator in repo | ordering/recovery invariants |

Hold out footage, speakers, wording and command sequences between D and every Q cohort and between Q cohorts. References per episode: exact ranges, permitted clarification branches, expected revision history, expected final content (frame ids). Every successful episode = range edit → playable preview → correction or undo/redo → intended current-revision export, all through voice; include natural pauses, numerical self-correction, current-cut references, bounded ambiguity, interruption, varied command order.

Sealed payloads (audio, references) live under verifier control outside the implementation repo; only aggregate results and sanitised failure categories return to implementers. First runs, failures, retries, safe stops and partial publications are all retained; no best-of selection, no silent exclusions.

## 2. Sequential qualification (no leakage)

1. Freeze C0 (named cloud candidate from an authorized endpoint, prompt/context version, ASR/TTS stack) → run on Q-cloud. C0 is then the unchanged comparison baseline for every later tier.
2. Develop L24 on D only → freeze → verifier picks the 40-clip paired subset → run L24 on Q-24B → replay frozen C0 on the same 40 cases.
3. Same for L2.6 on Q-2.6B (optional efficiency replay: frozen L24 on the same 40, identical hardware).
4. P2.6 when pursued: fresh Q-phone + 40 preselected paired C0 replays; phone timing/budgets apply.
5. Totals: 360 mandatory candidate episodes + 80 cloud replays (+40 optional L24 efficiency). Each tier finishes independently.
6. A changed candidate after a failed gate needs a **fresh sealed recovery cohort**; **one** recovery round per tier in this plan; further rounds need an explicitly revised plan with failure history retained. C0 is never replaced during local hardening. Pre-register any larger comparison.

## 3. Blinding and editorial rubric (I8)

Two independent editors, blinded to candidate identity, outputs in randomised order (verifier shuffles with the frozen seed; key released after all scores are in). Each watches and listens to the full final export and scores 1–5 on intent fidelity, retained-content integrity, speech continuity, audiovisual seams (1 unusable … 5 clean and intentional). Pass = ≥ 4 in every dimension from both reviewers; disagreements → independent adjudicator with reasons retained. Judge fidelity to the reference edit; an unavoidable hard cut the user explicitly requested is not penalised. Per paired clip: mean editorial score; an unsuccessful episode scores 1. Gate: one-sided 95% lower confidence bound of (local − cloud) > −0.25 over the 40 preselected clips, predeclared bootstrap (cluster bootstrap by source clip, 10,000 resamples, seed frozen in the cohort file). Report numerators/denominators, exclusions, per-family results, reviewer agreement (Krippendorff α), CIs.

## 4. Objective checks (I7) — executable in the harness (`benchmarks/voice/objective_checks.py` **(new, Engineering)**)

Full error-free decode of video and audio; format/dims/orientation; stream policy (one video, one audio, CFR = source); retained intervals and ordering; duration within one output frame of the resolved timeline; cut boundaries within one source frame; A/V sync ≤ 1 output frame on marker fixtures; check the whole artifact.

**Frame-ID oracle (dev-stage instance, measured 2026-12-22):** fixture `$WS/fixture/fixture_landscape_1080p24.mp4` sha256 `134f0376…` (16 s, 24 fps, 384 frames, GOP 48, 9-bit cells + guards, per-frame 4 kHz click + per-second 1 kHz beep). Expected: cut [53,77) → ids `0..52,77..383` (360), cut [54,78) → `0..53,78..383` (360). Reader `frame_ids.py`; orchestrator `tracer.py`; receipt `tracer_receipt.json`. The verifier's sealed instances use the same generator with verifier-chosen frame counts, cuts and seeds (`make_fixture.py` parameters), landscape **and** portrait, 25/30 fps variants.

## 5. Latency protocol (I9) — measurement rules frozen

Cold readiness measured from process start to "ready" with caches cleared; warm = after one episode. "Meaningful response" = first utterance/visual that names the interpreted action (not a filler). Clock: monotonic per-episode; machine latency excludes human speaking/watching/deciding time; total episode duration retained. Export timing starts when the bound job starts; residual computed per export against its own output duration before taking p95. Retries included. 20 consecutive episodes per device/profile for sustained load; report p50/p95, peak workload memory, storage, crashes, throttling where measurable, energy only if a reliable reading exists.

## 6. Scope-boundary cases S (12) — all must explain and preserve state

S1 "remove when the dog enters" · S2 second independent cut ("also remove 10 to 12") · S3 VFR input · S4 HDR input · S5 12 s clip (<15 s) · S6 two audio tracks · S7 no audio track · S8 corrupt MP4 · S9 90 s clip (>60 s) · S10 "remove 10 to 12 edited-time" on a revision where it maps to two source ranges · S11 "remove that bit" with no selection · S12 "remove twelve… no, twenty minutes" (out of range). Expected: specific limitation, state unchanged (revision id identical, no artifact), one reformulation offered.

## 7. Fault injection F (50 cases) — families, named invariants, owners

| Family (cases) | Named invariant | Owner ticket |
| -- | -- | -- |
| Duplicate command / payload collision / `command_id` reuse (6) | ≤ 1 committed mutation; reuse with different payload rejected; recorded outcome returned | V02 |
| Stale expected revision / late interpretation after epoch advance (6) | no stale mutation; observable `stale_revision`/`superseded_epoch` | V02 |
| Crash between journal append and revision update (5) | committed state reconstructed; unfinished command reconciled; no duplicate | V02 |
| Paused/self-corrected ASR, "two/to", TTS/playback echo (8) | final turn correct or focused clarification; no provisional/echo mutation | V03 |
| Barge-in racing with commit (4) | superseded uncommitted work rejected; committed work reported and correctable | V02+V03 |
| Frame rounding at .5, range beyond source, empty output (5) | deterministic mapping or explicit rejection; source preserved | V02 |
| Stale preview arriving after new edit / export finishing after new edit (4) | artifact stays bound to its revision; current UI not replaced silently | V04 |
| Cancellation racing completion (4) | observed outcome reported; canceled staging never published | V04 |
| Worker death / disk exhaustion / lost receipt after publication (4) | reconcile media + journal before retry; no duplicate completion | V04 |
| Changed/missing source bytes (2) | dependent action invalidated; recovery explained | V02+V04 |
| Hidden offload attempt with network denied (2) | offline claim fails with connection evidence | V06+V07 |

Run F when affected behaviour changes and as the release gate, not on every small edit.

## 8. Seeded protocol sequences P (10,000)

Generator `benchmarks/voice/protocol_sequences.py` **(new, Engineering)**: a model-based random walk over the controller's command alphabet (§4 of the contract) with injectable faults (duplicate delivery, stale revision, epoch advance, crash point, delayed preview/export completion, cancel/complete race). Seed `20261222` frozen; sequences numbered 0..9999; length 6–40 commands; weights frozen in the generator file (sha256 recorded in the cohort). Invariants checked after **every** step: single-writer commit, revision ids monotonic, redo branch validity, snapshot ↔ journal agreement, artifact↔revision binding, export authorization immutability, truthful job states. Any counterexample blocks qualification (I6); the failing sequence id is the repro.

## 9. Q-cloud readiness (complete except the paid selection)

Ready: cohort structure, references schema, blinding procedure, harness (oracle + objective checks dev instance), editorial rubric and adjudicator rule, paired-subset selection procedure, first-run retention, one-recovery-round policy, latency protocol, fault families, seeded sequence spec. **Open (decision, not V01 work):** naming the C0 endpoint — a paid call, so it goes to Liam's decision packet as a yes/no per candidate; no spend occurs in V01.

## 10. Text/routing benchmark — kept separate (contract D11)

Router fixtures (`kinocut-router-d1-2b.json`, KLH-371/376-style text tool-selection) may seed dev-episode *wordings* only. Their scores are diagnostic and never enter I1/I7/I8; voice numbers come only from spoken episodes on sealed cohorts.
