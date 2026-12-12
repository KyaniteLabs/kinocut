---
name: kinocut-repurpose
description: Use when turning one local video into a platform-ready short. Kinocut builds clip packages with manifests, review artifacts, and human approval gates.
---

# Kinocut Repurpose

This is a pre-kernel, path-based v1 skill. It guides an agent to produce a good short
clip from one local video using only shipped Kinocut tools. Do not invent commands,
providers, kernels, schedulers, uploaders, or publishing steps.

## Install

From a checkout of this repository, install the skill into a Claude Code-compatible
host that discovers local path skills:

```bash
mkdir -p .claude/skills && cp -R skills/kinocut-repurpose .claude/skills/kinocut-repurpose
```

Run the pinned Kinocut MCP server when MCP tools are available. Do not edit another host's configuration from this skill:

```bash
uvx kinocut==2.3.0
```

For CLI-only hosts, install and verify Kinocut:

```bash
pip install kinocut==2.3.0
kino doctor
```

## Current Tools

Use these shipped surfaces only:

- MCP: `video_repurpose_plan`, then `video_repurpose`.
  **How to reach them:** neither is listed by name on the default 18 tools.
  On the default surface, call them through the `video_plan_ops` family as
  `{"operation": "video_repurpose_plan", "params": {...}}`; `describe_operation`
  returns each one's parameters. To list them by name instead, start the server
  with `KINOCUT_TOOLS=profile:editor` (or `all`) and restart it after changing
  the variable. If neither `video_plan_ops` nor the named tools are available,
  stop and report that the repurpose tools are unavailable instead of retrying.
  The mapping is explicit:
  `profile:editor` carries `video_repurpose_plan`, `video_repurpose`, `video_review_card`, `video_job_status`;
- CLI: `repurpose-plan`, then `repurpose`.
- Optional support tools when needed: `info`, `video-ai-transcribe`, `generate-subtitles`,
  `subtitles`, `resize`, `normalize-audio`, `thumbnail`, `storyboard`,
  `video-quality-check`.

Useful CLI shape:

```bash
kino --format json info input.mp4
kino repurpose-plan input.mp4 --platforms youtube-shorts instagram-reel tiktok -o repurpose-out
kino repurpose input.mp4 --platforms youtube-shorts instagram-reel tiktok -o repurpose-out --min-score 0
kino video-quality-check repurpose-out/youtube_shorts.mp4
```

## Required Flow

1. Inspect the source path first with `info` or `video_info`. Confirm duration,
   resolution, aspect, and audio presence.
2. Choose one short-clip intent and two or three platforms. Prefer
   `youtube-shorts`, `instagram-reel`, and `tiktok` for vertical clips unless the user
   explicitly asks for horizontal or square.
3. Run `repurpose-plan` / `video_repurpose_plan` before rendering. Review the
   `repurpose_plan.json` for platform outputs, aspect ratios, target LUFS, max
   duration, and planned review artifacts.
4. Render with `repurpose` / `video_repurpose` only after the plan is plausible. If CLI `repurpose`
   exits 1 with `caption_qa_failed`, the burned captions failed caption QA (safe area, reading
   speed, timing): the rendered files were removed and `repurpose_manifest.json` is the failure
   record naming the failed gates. Fix the captions and rerun; `--min-score 0` and
   `--skip-release-checkpoint` do not lift that gate. Captions on every variant are laid out
   for its platform safe area and the safe-area verdict is read from the rendered pixels, so a
   cue no layout fits is refused as `safe_area`; shorten or re-time it. On `2.3.0+`, `--legacy-captions`
   keeps the old caption style and placement on 16:9 and 1:1 variants: their verdict then
   reports the captions as outside the safe area and the package is not refused for that alone.
   The `youtube` preset carries no caption block, so a YouTube package burns no captions.
5. Inspect the rendered manifest, thumbnails, storyboards, and release checkpoint output.
6. Stop at human review. Do not publish, schedule, upload, or claim final approval.

### Rendering over MCP is a submitted job

The CLI `repurpose` renders before it returns. The MCP `video_repurpose` does not:
it submits one durable render job and returns at once with `project_dir`, `job_id`,
`status` (usually `queued` or `running`) and a `clips` list (carrying both
project-relative `output`/`receipt_ref` and absolute `output_path`/`receipt_path`).
A successful call means the job was accepted, not that any clip exists yet or
passed review.

- **Poll progress with `video_job_status`.** Call `video_job_status(project_dir, job_id)`
  (read-only, also reachable via `video_qc_ops` once registered) or inspect
  `<receipt_path>` to read `steps`, `completed_steps`, `total_steps`, `percent`, and
  `clips[].exists`. Treat a clip as ready only when `status` is `succeeded`/`completed`
  (or every step reads `completed`) and its `output_path` file exists on disk. If the job
  failed or stalled, report the `job_id` and error; do not resubmit the job to "retry",
  which renders a second copy.
- **Deliver finished clips for human review.** Never treat a finished job as approved.
  Emit each ready clip's `MEDIA:<abs_path>` (`clips[].media_line` / `clips[].output_path`)
  alone on its own line (never rewrite to `~/`) so Hermes Desktop renders the inline QC
  player and chat channels deliver the video natively; optionally call `video_review_card`
  (via `video_edit_ops`) for a contact-sheet fallback. Steps 5 and 6 apply unchanged.

## Guardrails

- Captions: if speech matters and captions are missing, create or request an SRT before
  final review. Use `video-ai-transcribe` only when the host has the optional dependency;
  otherwise ask for a transcript or use `generate-subtitles` from provided text. Burn
  captions with `subtitles` only when the user wants burned-in captions.
- Audio: preserve voice intelligibility. Use `normalize-audio` or the repurpose tool's
  target LUFS defaults. Re-check clips that sound clipped, silent, or out of sync.
- Aspect: respect each platform manifest. Vertical short clips are `9:16`; square posts
  are `1:1`; YouTube landscape is `16:9`. Do not crop important faces or text blindly.
- Pacing: keep the clip short and legible. If the source is too long for the selected
  platform, trim first with the existing `trim` command, then repurpose the trimmed path.
- Output review: require a manifest, thumbnail, storyboard, quality check, and release
  checkpoint artifact before handoff. Human review is mandatory before public use.
- Local-only: keep paths explicit and local. Do not download, upload, post, publish, or
  call cloud services unless the user separately asks and approves that external step.

## Deterministic Demo

Run the bundled demo recipe from the repository root:

```bash
python examples/repurpose_current_tools_demo.py --output-dir /tmp/kinocut-repurpose-demo
```

Dry-run the exact recipe without rendering:

```bash
python examples/repurpose_current_tools_demo.py --dry-run
```

The script creates a deterministic FFmpeg fixture, runs `repurpose-plan`, renders
`youtube-shorts` and `instagram-reel` variants with current Kinocut CLI commands, then
checks the manifest and review artifacts.
