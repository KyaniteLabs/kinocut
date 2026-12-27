# Kinocut

A guardrailed local video-production surface for AI agents and humans: probe media, choose typed edits/plans, render with FFmpeg or optional engines, inspect receipts/quality, then obtain human release approval. It is a Python MCP server/library and `kino` CLI, not a hosted editor or automatic permission to publish.

## Existing surfaces

- Typed FFmpeg editing/audio/compositing/caption operations, metadata probes, timeline/workflow/repurposing and quality/release paths.
- Compact default MCP discovery plus typed operation families and searchable/profile-selected tools. Actual default discovery returns 18 tools (8-tool hot path + family layer); README's full-catalog/published-release counts describe a different surface and must not be substituted for that number.
- Optional Hyperframes/Revideo, transcription/stem/upscale and image/sound/AI-video/review integrations. Dependencies/providers/models are capability-specific, not included or accepted merely because the base package installs.
- Video Receipt/provenance, explicit overwrite consent, source/output checks and human review gates. Planning, rendering, acceptance and publication remain distinct operations.
- Offline Edit-Bay Cinema-Glass human-review surfaces (`2.5.0` candidate): projection-gate `review.html`, blinded A/B split-wipe comparator, procedural stem-waveform/LUFS audio audition deck, `< 4 KB`-CSS inline `video_review_card`, Hermes Desktop Studio (`9:16` safe-zone + caption guides and live ETA pane), and Chrome/Chromium/Brave MV3 Companion (`Bay Inspector` + bidirectional Native Messaging theme sync) driven by `kino theme` (`01 Calcite`, `02 Edit Bay`, `03 Safelight`, or live `omarchy` follow) with bundled WOFF2 fonts and `6×11` WCAG optical contrast.
- Bounded local resource architecture (`2.5.0` candidate): `O(1)` streaming FFmpeg frame/PCM sinks (`186.76x` aggregate peak heap drop, up to `1,716.79x`), vectorized NumPy/SciPy DSP (`45.20x` 9-kernel speedup), content-addressed Revideo dependency reuse (`300.20x` warm hit), stat-keyed `ffprobe` and `0o600` encoder capability caches, compiled POSIX C `process_guardian` (`3.43x`), lazy client exports (`2.07x`), and `KINOCUT_COMPACT_SCHEMAS=1` (`-35.2%` full `tools/list` bytes).
- Templates, QA fixtures/golden packs and workflow specs support development; they are not rights-cleared user footage, a quality guarantee or current benchmark certification.

## See also

[ARCHITECTURE.md](ARCHITECTURE.md), [README.md](README.md) and the [domain vocabulary](CONTEXT.md).
