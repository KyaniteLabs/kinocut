// Kinocut desktop plugin for Hermes Desktop (opt-in).
//
// Registers:
//   1. `TOOL_MEDIA_RENDERER_AREA` (`mcp__kinocut__*`) for native HTTP-range inline video QC cards
//      with audio, QC metadata strip, CSS SVG safe-zone overlays, and session-targeted composer actions.
//   2. `host.openWorkspace('kinocut-renders', { surface: 'tool-panel', ... })` Studio drawer with
//      persistent `ctx.storage` history, gateway disconnect tracking, family `args.operation` unwrap,
//      and `ctx.os.revealPath` / `captureGatewayFileDownload` / `writeClipboardText` file actions.
//   3. Quiet persistent `STATUSBAR_AREAS.right` chip, `PALETTE_AREA` command, and optional `ctx.pet?.say`.
//
// Plain uncompiled ESM: no JSX, zero relative/URL imports; `@hermes/plugin-sdk`, `react`, and
// `react/jsx-runtime` only. Newer SDK symbols are feature-detected via namespace import.
import * as sdk from '@hermes/plugin-sdk'
import { useEffect, useState } from 'react'
import { jsx, jsxs } from 'react/jsx-runtime'

const host = sdk.host || {}
const STATUSBAR_AREAS = sdk.STATUSBAR_AREAS || { left: 'statusBar.left', right: 'statusBar.right' }
const PALETTE_AREA = sdk.PALETTE_AREA || 'commandPalette'
const TOOL_MEDIA_RENDERER_AREA =
  typeof sdk.TOOL_MEDIA_RENDERER_AREA === 'string' && sdk.TOOL_MEDIA_RENDERER_AREA
    ? sdk.TOOL_MEDIA_RENDERER_AREA
    : null
const captureGatewayFileDownload =
  typeof sdk.captureGatewayFileDownload === 'function' ? sdk.captureGatewayFileDownload : null
const writeClipboardText =
  typeof sdk.writeClipboardText === 'function' ? sdk.writeClipboardText : null

// --- reducer:begin (pure; no SDK use; keep self-contained) ---
const MAX_RECENT = 10
const MAX_ACTIVE = 50
const STALL_GAP_MS = 10_000
const STALE_ACTIVE_MS = 5 * 60 * 1000
const STORAGE_KEY = 'recent-renders-v1'

// Inspection tools appear in Activity; tests/test_desktop_plugin_lookups.py checks this list.
export const LOOKUP_TOOLS = new Set([
  'describe_operation',
  'list_operations',
  'search_tools',
  'video_conversation',
  'video_conversation_capabilities',
  'video_direct',
  'video_doctor',
  'video_info',
  'video_info_detailed',
  'video_job_status',
  'video_quality_check'
])

// Additional read-only/inspection/planning operations (direct or unwrapped from family dispatchers).
export const ACTIVITY_OPS = new Set([
  'hyperframes_catalog',
  'hyperframes_compositions',
  'hyperframes_doctor',
  'hyperframes_info',
  'hyperframes_inspect',
  'hyperframes_validate',
  'shorts_plan_show',
  'sound_capabilities',
  'sound_plan_validate',
  'sound_qa_asr',
  'sound_qa_loudness',
  'video_ai_scene_detect',
  'video_analyze',
  'video_audio_waveform',
  'video_capabilities',
  'video_compare_quality',
  'video_cost_ledger',
  'video_design_quality_check',
  'video_detect_scenes',
  'video_dub_plan',
  'video_estimate_operation',
  'video_find_moments',
  'video_hook_candidates',
  'video_inspect_temporal',
  'video_intent',
  'video_language_coverage',
  'video_learning_report',
  'video_metric_qc',
  'video_preflight',
  'video_propose_broll',
  'video_publish_validate',
  'video_punch_zoom_plan',
  'video_qc_narrative',
  'video_qc_vision',
  'video_read_metadata',
  'video_release_checkpoint',
  'video_repurpose_plan',
  'video_rescue_inspect',
  'video_rescue_plan',
  'video_review_decide',
  'video_review_run',
  'video_seek_frame',
  'video_template_preview',
  'video_timeline_ir_validate',
  'video_workflow_inspect',
  'video_workflow_plan',
  'video_workflow_validate'
])

export const FAMILY_TOOLS = new Set([
  'audio_ops',
  'image_ops',
  'platform_ops',
  'video_ai_ops',
  'video_edit_ops',
  'video_effects_ops',
  'video_plan_ops',
  'video_qc_ops'
])

export function runKind(tool) {
  return LOOKUP_TOOLS.has(tool) || ACTIVITY_OPS.has(tool) ? 'activity' : 'render'
}

// Keep the newest MAX_RECENT of each kind, so a burst of lookups never pushes renders out.
function capPerKind(items) {
  const seen = { render: 0, activity: 0 }
  return items.filter(item => {
    const k = item.kind === 'activity' ? 'activity' : 'render'
    return ++seen[k] <= MAX_RECENT
  })
}

export function initialRenders() {
  return { active: {}, recent: [], finished: [], nextHistoryId: 1 }
}

export function shortToolName(name) {
  const parts = String(name || '').split('__')
  return parts[parts.length - 1] || String(name || '')
}

export function isKinocutTool(name) {
  if (typeof name !== 'string' || !name) return false
  const parts = name.split('__')
  // Namespaced MCP calls belong to Kinocut only when the server is Kinocut.
  if (parts[0] === 'mcp' && parts.length >= 3) return parts[1].toLowerCase().includes('kinocut')
  return /^(video_|audio_|kinocut)/i.test(name)
}

function parseArgsObject(rawArgs) {
  if (!rawArgs) return null
  if (typeof rawArgs === 'object' && !Array.isArray(rawArgs)) return rawArgs
  if (typeof rawArgs === 'string') {
    const trimmed = rawArgs.trim()
    if (trimmed.startsWith('{')) {
      try {
        const parsed = JSON.parse(trimmed)
        return parsed && typeof parsed === 'object' && !Array.isArray(parsed) ? parsed : null
      } catch {
        return null
      }
    }
  }
  return null
}

export function unwrapOperationName(rawTool, payloadArgs, existingOp = null, resultOp = null) {
  if (!FAMILY_TOOLS.has(rawTool)) return rawTool
  const args = parseArgsObject(payloadArgs)
  const candidate =
    (args && (nonEmptyString(args.operation) || nonEmptyString(args.name) || nonEmptyString(args.op) || nonEmptyString(args.operation_name))) ||
    nonEmptyString(existingOp) ||
    nonEmptyString(resultOp)
  if (candidate && !FAMILY_TOOLS.has(candidate)) return candidate
  return rawTool
}

export function clampPercent(value) {
  if (typeof value !== 'number' && !(typeof value === 'string' && value.trim())) return null
  const n = Number(value)
  if (value === null || value === undefined || !Number.isFinite(n)) return null
  return Math.min(100, Math.max(0, Math.round(n)))
}

export function formatDuration(ms) {
  if (typeof ms !== 'number' || !Number.isFinite(ms) || ms < 0) return ''
  const roundedMs = Math.round(ms)
  if (roundedMs < 1000) return `${roundedMs} ms`
  const tenths = Math.round(ms / 100)
  if (tenths < 600) return `${(tenths / 10).toFixed(1)} s`
  const totalSeconds = Math.round(ms / 1000)
  const mins = Math.floor(totalSeconds / 60)
  const secs = totalSeconds % 60
  return `${mins} m ${secs} s`
}

const FAILED_STATUSES = new Set(['failed', 'error', 'cancelled', 'canceled'])
const QUEUED_STATUSES = new Set(['queued', 'pending'])
const SUBMITTED_STATUSES = new Set(['submitted'])
const RUNNING_STATUSES = new Set(['running', 'in_progress', 'started'])
const DONE_STATUSES = new Set(['done', 'completed', 'succeeded', 'finished', 'ok'])

function normalizeLifecycleStatus(value) {
  if (typeof value !== 'string') return null
  const s = value.trim().toLowerCase()
  if (FAILED_STATUSES.has(s)) return 'failed'
  if (QUEUED_STATUSES.has(s)) return 'queued'
  if (SUBMITTED_STATUSES.has(s)) return 'submitted'
  if (RUNNING_STATUSES.has(s)) return 'running'
  if (DONE_STATUSES.has(s)) return 'done'
  return null
}

function nonEmptyString(value) {
  return typeof value === 'string' && value.trim() ? value.trim() : null
}

function finiteNumber(value) {
  return typeof value === 'number' && Number.isFinite(value) ? value : null
}

function normalizeClip(clip, projectDir) {
  if (!clip || typeof clip !== 'object') return null
  const outputRel = nonEmptyString(clip.output)
  const outputPath =
    nonEmptyString(clip.output_path) ||
    (projectDir && outputRel ? `${projectDir.replace(/\/+$/, '')}/${outputRel.replace(/^\/+/, '')}` : null)
  const receiptRel = nonEmptyString(clip.receipt_ref)
  const receiptPath =
    nonEmptyString(clip.receipt_path) ||
    (projectDir && receiptRel ? `${projectDir.replace(/\/+$/, '')}/${receiptRel.replace(/^\/+/, '')}` : null)
  return {
    platform: nonEmptyString(clip.platform) || nonEmptyString(clip.output_id) || '',
    output: outputRel,
    outputPath,
    receiptPath,
    mediaLine: nonEmptyString(clip.media_line),
    jobId: nonEmptyString(clip.job_id),
    exists: typeof clip.exists === 'boolean' ? clip.exists : null
  }
}

function extractArtifacts(obj) {
  if (!obj || typeof obj !== 'object') {
    return {
      jobId: null,
      projectDir: null,
      outputPath: null,
      mediaLine: null,
      reviewCardPath: null,
      previewDirective: null,
      playsInline: null,
      artifactSha256: null,
      clips: []
    }
  }
  const jobObj = obj.job && typeof obj.job === 'object' ? obj.job : null
  const reviewCard = obj.review_card && typeof obj.review_card === 'object' ? obj.review_card : null
  const reviewObj = obj.review && typeof obj.review === 'object' ? obj.review : null
  const projectDir = nonEmptyString(obj.project_dir)
  const jobId = nonEmptyString(obj.job_id) || nonEmptyString(jobObj?.job_id) || nonEmptyString(obj.jobId)
  const outputPath =
    nonEmptyString(obj.output_path) ||
    nonEmptyString(reviewObj?.output_path) ||
    nonEmptyString(obj.output) ||
    nonEmptyString(obj.video_path) ||
    nonEmptyString(obj.file)
  const mediaLine = nonEmptyString(obj.media_line) || nonEmptyString(reviewObj?.media_line)
  const reviewCardPath =
    nonEmptyString(reviewCard?.output_path) ||
    (obj.operation === 'review_card' ? nonEmptyString(obj.output_path) : null)
  const previewDirective = nonEmptyString(obj.preview_directive)
  const playsInline = typeof obj.plays_inline === 'boolean' ? obj.plays_inline : null
  const artifactSha256 =
    nonEmptyString(obj.input_sha256) ||
    nonEmptyString(reviewCard?.input_sha256) ||
    nonEmptyString(obj.artifact_sha256) ||
    nonEmptyString(reviewObj?.sha256) ||
    nonEmptyString(obj.approval_digest) ||
    nonEmptyString(obj.sha256)
  const clips = Array.isArray(obj.clips)
    ? obj.clips.map(c => normalizeClip(c, projectDir)).filter(Boolean)
    : []
  return {
    jobId,
    projectDir,
    outputPath,
    mediaLine,
    reviewCardPath,
    previewDirective,
    playsInline,
    artifactSha256,
    clips
  }
}

function mergeArtifacts(a, b) {
  return {
    jobId: b.jobId || a.jobId,
    projectDir: b.projectDir || a.projectDir,
    outputPath: b.outputPath || a.outputPath,
    mediaLine: b.mediaLine || a.mediaLine,
    reviewCardPath: b.reviewCardPath || a.reviewCardPath,
    previewDirective: b.previewDirective || a.previewDirective,
    playsInline: b.playsInline !== null ? b.playsInline : a.playsInline,
    artifactSha256: b.artifactSha256 || a.artifactSha256,
    clips: b.clips.length > 0 ? b.clips : a.clips
  }
}

function hasConcreteResultEvidence(obj) {
  if (!obj || typeof obj !== 'object' || Array.isArray(obj)) return false
  if (obj.success === true || obj.ok === true) return true
  if (
    nonEmptyString(obj.output_path) ||
    nonEmptyString(obj.output) ||
    nonEmptyString(obj.media_line) ||
    nonEmptyString(obj.preview_directive) ||
    Number.isFinite(obj.size_bytes) ||
    Number.isFinite(obj.size_mb)
  ) {
    return true
  }
  if (Array.isArray(obj.clips) && obj.clips.length > 0) return true
  return false
}

// Hermes hands MCP results to tool.complete as text: `{ result: "<JSON>" }`, sometimes
// nested once more, or as MCP `{ structuredContent, content: [{ type: 'text', text }] }`.
// Unwrap up to four layers of JSON strings, `result`, `structuredContent`, or text content.
function inspectResult(value) {
  let result = value
  let failed = false
  let message = ''
  let summary = ''
  let lifecycle = null
  let explicitSuccess = false
  let lastObject = null
  let artifacts = extractArtifacts(null)

  for (let depth = 0; depth <= 4; depth++) {
    if (typeof result === 'string' && depth < 4) {
      const trimmed = result.trim()
      if (trimmed.startsWith('{') || trimmed.startsWith('[')) {
        try {
          result = JSON.parse(trimmed)
          continue
        } catch {
          break
        }
      }
      break
    }
    if (!result || typeof result !== 'object') break
    lastObject = result
    artifacts = mergeArtifacts(artifacts, extractArtifacts(result))
    const statusCandidate =
      normalizeLifecycleStatus(result.status) ||
      normalizeLifecycleStatus(result.job_status) ||
      normalizeLifecycleStatus(result.job?.status)
    if (statusCandidate) {
      if (statusCandidate === 'failed') failed = true
      lifecycle = statusCandidate
    }
    if (failureOf(result)) failed = true
    if (result.success === true || result.ok === true) explicitSuccess = true
    if (typeof result.summary === 'string' && result.summary.trim()) summary = result.summary.trim()
    message = errorText(result.error) || errorText(result) || message

    if (depth === 4) break
    if (result.structuredContent && typeof result.structuredContent === 'object') {
      result = result.structuredContent
      continue
    }
    if ('result' in result && result.result !== undefined && (failed || !('success' in result) || typeof result.result === 'object' || typeof result.result === 'string')) {
      if (!('success' in result) || failed) {
        result = result.result
        continue
      }
    }
    if (Array.isArray(result.content)) {
      const textBlock = result.content.find(c => c && typeof c.text === 'string' && c.text.trim())
      if (textBlock) {
        const trimmed = textBlock.text.trim()
        if (trimmed.startsWith('{')) {
          try {
            result = JSON.parse(trimmed)
            continue
          } catch {
            // Leave plain text content intact as diagnostic message.
          }
        }
      }
    }
    break
  }
  return {
    result: lastObject || result,
    failed,
    lifecycle,
    explicitSuccess,
    artifacts,
    summary,
    message: typeof result === 'string' ? result || message : message
  }
}

export function unwrapResult(value) {
  const { result } = inspectResult(value)
  return result && typeof result === 'object' ? result : null
}

function formatCaptionQa(raw) {
  if (typeof raw === 'string' && raw.trim()) return raw.trim()
  if (typeof raw === 'boolean') return raw ? 'pass' : 'fail'
  if (raw && typeof raw === 'object') {
    if (typeof raw.passed === 'boolean') return raw.passed ? 'pass' : 'fail'
    if (typeof raw.verdict === 'string' && raw.verdict.trim()) return raw.verdict.trim()
  }
  return null
}

function formatQcVerdict(obj, review) {
  const raw = obj?.qc_verdict ?? review?.qc_verdict ?? obj?.verdict ?? review?.verdict
  if (typeof raw === 'string' && raw.trim()) return raw.trim()
  const passed = typeof obj?.passed === 'boolean' ? obj.passed : typeof review?.passed === 'boolean' ? review.passed : null
  if (passed !== null) return passed ? 'pass' : 'fail'
  return null
}

export function extractQcMeta(value) {
  const details = inspectResult(value)
  const obj = details.result && typeof details.result === 'object' ? details.result : {}
  const review = obj.review && typeof obj.review === 'object' ? obj.review : {}
  const info = obj.info && typeof obj.info === 'object' ? obj.info : {}
  const src = { ...info, ...obj, ...review }

  const duration = finiteNumber(src.duration) ?? finiteNumber(src.duration_s)
  const width = finiteNumber(src.width)
  const height = finiteNumber(src.height)
  const resolution =
    nonEmptyString(src.resolution) ||
    (width && height ? `${Math.round(width)}x${Math.round(height)}` : null)
  const fps = finiteNumber(src.fps)
  const codec = nonEmptyString(src.codec) || nonEmptyString(src.video_codec)
  const sizeBytes = outputSize(src)
  const audioLufs = finiteNumber(src.audio_lufs) ?? finiteNumber(src.lufs)
  const captionQa = formatCaptionQa(src.caption_qa)
  const qcVerdict = formatQcVerdict(obj, review)
  const sha256 = details.artifacts.artifactSha256

  return {
    duration,
    resolution,
    fps,
    codec,
    sizeBytes,
    audioLufs,
    captionQa,
    qcVerdict,
    sha256,
    mediaLine: details.artifacts.mediaLine,
    outputPath: details.artifacts.outputPath,
    reviewCardPath: details.artifacts.reviewCardPath
  }
}

function failureOf(r) {
  if (!r || typeof r !== 'object') return false
  if (r.error || r.ok === false || r.success === false || r.isError === true || r.is_error === true) return true
  return normalizeLifecycleStatus(r.status) === 'failed'
}

// The SDK doc does not name a failure field on tool.complete; accept the plausible ones,
// on the payload itself and on its (possibly text-wrapped / structuredContent) result.
export function isFailedComplete(payload) {
  if (!payload) return false
  if (failureOf(payload)) return true
  return inspectResult(payload.result).failed
}

function classifyComplete(payload, details) {
  if (failureOf(payload) || details.failed) return 'failed'
  const payloadLifecycle = normalizeLifecycleStatus(payload.status)
  if (details.lifecycle === 'queued' || payloadLifecycle === 'queued') return 'queued'
  if (details.lifecycle === 'submitted' || payloadLifecycle === 'submitted') return 'submitted'
  if (details.lifecycle === 'running' || payloadLifecycle === 'running') return 'running'
  // A durable job submission with a job_id and no completed output is never finished yet.
  if (
    details.artifacts.jobId &&
    details.lifecycle !== 'done' &&
    payloadLifecycle !== 'done' &&
    !details.artifacts.outputPath &&
    !details.artifacts.clips.some(c => c.exists === true)
  ) {
    return details.explicitSuccess || payload.ok === true || payload.success === true ? 'submitted' : 'unknown'
  }
  if (
    details.lifecycle === 'done' ||
    payloadLifecycle === 'done' ||
    details.explicitSuccess ||
    payload.ok === true ||
    payload.success === true ||
    hasConcreteResultEvidence(details.result)
  ) {
    return 'done'
  }
  return 'unknown'
}

function outputSize(result) {
  if (Number.isFinite(result?.size_bytes) && result.size_bytes >= 0) return result.size_bytes
  if (Number.isFinite(result?.size_mb)) {
    const bytes = result.size_mb * 1024 ** 2
    if (Number.isFinite(bytes) && bytes >= 0) return bytes
  }
  return null
}

export function estimateRemainingMs(previous, percent, now) {
  if (!previous || previous.percent === null || percent === null || percent >= 100) return null
  const elapsed = now - previous.at
  const advanced = percent - previous.percent
  if (elapsed < 250 || advanced < 15) return null
  return Math.round(elapsed * (100 - percent) / advanced)
}

export function effectiveRemainingMs(entry, now) {
  if (!entry || entry.remainingMs === null || entry.remainingMs === undefined || entry.stale) return null
  if (entry.lastAdvanceAt !== null && typeof now === 'number' && now - entry.lastAdvanceAt >= STALL_GAP_MS) {
    return null
  }
  return entry.remainingMs
}

function errorText(err) {
  if (!err) return ''
  if (typeof err === 'string') return err
  if (typeof err === 'object' && typeof err.message === 'string') return err.message
  if (typeof err === 'object' && Array.isArray(err.content)) {
    const t = err.content.find(c => c && typeof c.text === 'string')
    if (t) return t.text
  }
  return ''
}

// Two sessions or gateway connections can both use tool_id "call_1". The scope (profile,
// connection, session) keeps their rows apart; with no scope the key is the bare id.
export function eventScope(frame) {
  if (!frame || typeof frame !== 'object') return ''
  return [frame.profile, frame.connectionId, frame.session_id]
    .map(v => (typeof v === 'string' || typeof v === 'number' ? String(v) : ''))
    .join('|')
    .replace(/^\|+$/, '')
}

function runKey(scope, id) {
  return scope ? `${scope}#${id}` : String(id)
}

export function serializeRenders(renders) {
  const recent = Array.isArray(renders?.recent) ? capPerKind(renders.recent) : []
  const nextHistoryId = Number.isInteger(renders?.nextHistoryId) && renders.nextHistoryId > 0 ? renders.nextHistoryId : 1
  return { recent, nextHistoryId }
}

export function hydrateRenders(saved) {
  if (!saved || typeof saved !== 'object' || !Array.isArray(saved.recent)) return initialRenders()
  const validRows = saved.recent.filter(
    r => r && typeof r === 'object' && typeof r.tool === 'string' && typeof r.status === 'string'
  )
  const recent = capPerKind(
    validRows.map(r => ({
      ...r,
      kind: runKind(r.tool),
      clips: Array.isArray(r.clips) ? r.clips : []
    }))
  )
  const maxId = recent.reduce((m, r) => (Number.isInteger(r.historyId) && r.historyId > m ? r.historyId : m), 0)
  const savedNext = Number.isInteger(saved.nextHistoryId) ? saved.nextHistoryId : 1
  return {
    active: {},
    recent,
    finished: [],
    nextHistoryId: Math.max(1, savedNext, maxId + 1)
  }
}

function evictOverflowActive(activeMap, recentList, now) {
  const entries = Object.values(activeMap)
  if (entries.length <= MAX_ACTIVE) return { active: activeMap, recent: recentList }
  const sorted = [...entries].sort(
    (a, b) => (a.lastUpdatedAt ?? a.startedAt ?? 0) - (b.lastUpdatedAt ?? b.startedAt ?? 0)
  )
  const excess = sorted.length - MAX_ACTIVE
  const active = { ...activeMap }
  let recent = recentList
  for (let i = 0; i < excess; i++) {
    const evicted = sorted[i]
    delete active[evicted.key]
    const staleRow = {
      key: `${evicted.key}@${evicted.historyId}`,
      runKey: evicted.key,
      historyId: evicted.historyId,
      tool_id: evicted.tool_id,
      name: evicted.name,
      tool: evicted.tool,
      kind: runKind(evicted.tool),
      status: 'stale',
      durationMs: typeof now === 'number' && now >= evicted.startedAt ? now - evicted.startedAt : null,
      sizeBytes: null,
      jobId: null,
      projectDir: null,
      outputPath: null,
      mediaLine: null,
      reviewCardPath: null,
      previewDirective: null,
      playsInline: null,
      artifactSha256: null,
      clips: [],
      message: evicted.message || 'No recent updates; moved out of active list.',
      finishedAt: now
    }
    recent = capPerKind([staleRow, ...recent.filter(r => r.historyId !== evicted.historyId)])
  }
  return { active, recent }
}

// Keys of finished runs, so a late progress frame or a duplicate complete does not
// resurrect or re-record a run. A start for a finished key does reopen it: providers
// reuse tool ids (e.g. "call_0" every turn), and Hermes start frames carry no timestamp
// that could tell a reuse from a replay. The desktop gateway does not replay tool.start.
const MAX_FINISHED = 200

// event: { type: 'start' | 'progress' | 'complete' | 'tick' | 'disconnect' | 'dismiss', payload?, scope?, now?, key?, staleAfterMs? }
export function reduceRenders(state, event) {
  const prev = state || initialRenders()
  const finished = prev.finished || []
  const nextHistoryId = prev.nextHistoryId || 1
  if (!event) return prev
  const scope = typeof event.scope === 'string' ? event.scope : ''
  const now = typeof event.now === 'number' ? event.now : 0
  const payload = (event && event.payload) || {}

  if (event.type === 'dismiss') {
    const targetKey = event.key || (payload.tool_id ? runKey(scope, payload.tool_id) : null)
    if (!targetKey || !Object.hasOwn(prev.active, targetKey)) return prev
    const active = { ...prev.active }
    delete active[targetKey]
    return { ...prev, active }
  }

  if (event.type === 'tick' || event.type === 'reconcile') {
    const staleAfterMs = typeof event.staleAfterMs === 'number' ? event.staleAfterMs : STALE_ACTIVE_MS
    let changed = false
    const active = {}
    for (const [k, entry] of Object.entries(prev.active)) {
      const stalled = entry.lastAdvanceAt !== null && now - entry.lastAdvanceAt >= STALL_GAP_MS
      const lastSeen = entry.lastUpdatedAt ?? entry.startedAt ?? 0
      const isStale = entry.stale || (staleAfterMs > 0 && now - lastSeen >= staleAfterMs)
      const nextRemaining = stalled || isStale ? null : entry.remainingMs
      const nextStatus = isStale ? 'stale' : entry.status || 'running'
      if (nextRemaining !== entry.remainingMs || Boolean(isStale) !== Boolean(entry.stale) || nextStatus !== entry.status) {
        changed = true
        active[k] = {
          ...entry,
          status: nextStatus,
          stale: Boolean(isStale),
          remainingMs: nextRemaining,
          progressSample: stalled || isStale ? null : entry.progressSample
        }
      } else {
        active[k] = entry
      }
    }
    return changed ? { ...prev, active } : prev
  }

  if (event.type === 'disconnect') {
    let changed = false
    const active = {}
    for (const [k, entry] of Object.entries(prev.active)) {
      const matchesScope = !scope || entry.scope === scope || k.startsWith(`${scope}#`)
      if (matchesScope && (!entry.stale || entry.remainingMs !== null)) {
        changed = true
        active[k] = {
          ...entry,
          status: 'stale',
          stale: true,
          remainingMs: null,
          progressSample: null,
          message: entry.message || 'Disconnected; final status unknown.'
        }
      } else {
        active[k] = entry
      }
    }
    return changed ? { ...prev, active } : prev
  }

  const id = payload.tool_id
  const key = id ? runKey(scope, id) : null
  const existing = key && Object.hasOwn(prev.active, key) ? prev.active[key] : null

  // Handle a nameless complete without tool_id by marking matching-scope active entries stale
  // (never silently leaking active rows as live forever, and never falsely marking them failed).
  if (event.type === 'complete' && !id && !payload.name) {
    let changed = false
    const active = {}
    for (const [k, entry] of Object.entries(prev.active)) {
      const matchesScope = !scope || entry.scope === scope || k.startsWith(`${scope}#`)
      if (matchesScope && (!entry.stale || entry.remainingMs !== null)) {
        changed = true
        active[k] = {
          ...entry,
          status: 'stale',
          stale: true,
          remainingMs: null,
          progressSample: null,
          message: entry.message || 'Completion frame lacked tool identity; status unknown.'
        }
      } else {
        active[k] = entry
      }
    }
    return changed ? { ...prev, active } : prev
  }

  if (!id) return prev
  // Accept progress/complete for an already-tracked active run even if `name` is omitted.
  const name = typeof payload.name === 'string' && payload.name ? payload.name : existing ? existing.name : ''
  if (!isKinocutTool(name)) return prev
  const rawTool = shortToolName(name)
  const payloadArgs = payload.args ?? payload.arguments

  if (event.type === 'start' || event.type === 'progress') {
    if (event.type === 'progress' && finished.includes(key)) return prev
    const tool = unwrapOperationName(rawTool, payloadArgs, existing?.operation)
    const operation = FAMILY_TOOLS.has(rawTool) && tool !== rawTool ? tool : existing?.operation || null
    const percent = event.type === 'progress' ? clampPercent(payload.percent) : null
    if (percent !== null && existing?.percent != null && percent < existing.percent) return prev
    const historyId = existing ? existing.historyId : nextHistoryId
    let progressSample = existing?.progressSample ?? null
    let lastAdvanceAt = existing?.lastAdvanceAt ?? null
    let remainingMs = existing?.remainingMs ?? null
    let etaAt = existing?.etaAt ?? null
    const stalled = lastAdvanceAt !== null && now - lastAdvanceAt >= STALL_GAP_MS
    if (percent !== null) {
      const advanced = existing?.percent == null || percent > existing.percent
      if (percent === 100) {
        progressSample = { percent, at: now }
        lastAdvanceAt = now
        remainingMs = null
        etaAt = null
      } else if (!progressSample || stalled) {
        progressSample = { percent, at: now }
        lastAdvanceAt = now
        remainingMs = null
        etaAt = null
      } else if (advanced) {
        lastAdvanceAt = now
        const estimate = estimateRemainingMs(progressSample, percent, now)
        if (estimate !== null) {
          progressSample = { percent, at: now }
          remainingMs = estimate
          etaAt = now
        }
      }
    } else if (stalled) {
      // Message-only progress after a stall gap must drop the frozen ETA.
      progressSample = null
      remainingMs = null
      etaAt = null
    }
    const next = {
      key,
      scope,
      historyId,
      tool_id: id,
      name,
      tool,
      operation,
      status: 'running',
      stale: false,
      startedAt: existing ? existing.startedAt : now,
      lastUpdatedAt: now,
      percent: percent !== null ? percent : existing ? existing.percent : null,
      progressSample,
      lastAdvanceAt,
      remainingMs,
      etaAt,
      message: typeof payload.message === 'string' && payload.message ? payload.message : existing ? existing.message : ''
    }
    const nextActiveRaw = { ...prev.active, [key]: next }
    const { active, recent } = evictOverflowActive(nextActiveRaw, prev.recent, now)
    return {
      active,
      recent,
      finished: event.type === 'start' ? finished.filter(k => k !== key) : finished,
      nextHistoryId: existing ? nextHistoryId : nextHistoryId + 1
    }
  }

  if (event.type === 'complete') {
    if (!existing && finished.includes(key)) return prev
    const active = { ...prev.active }
    delete active[key]
    const historyId = existing ? existing.historyId : nextHistoryId
    const historyKey = `${key}@${historyId}`
    const details = inspectResult(payload.result)
    const tool = unwrapOperationName(rawTool, payloadArgs, existing?.operation, details.result?.operation)
    const status = classifyComplete(payload, details)
    const failed = status === 'failed'
    const durationMs =
      typeof payload.duration_s === 'number' && Number.isFinite(payload.duration_s)
        ? Math.max(0, Math.round(payload.duration_s * 1000))
        : existing
          ? Math.max(0, now - existing.startedAt)
          : null
    const terminalSummary =
      (typeof payload.summary === 'string' && payload.summary.trim() ? payload.summary.trim() : '') ||
      details.summary
    let message = ''
    if (failed) {
      message = errorText(payload.error) || details.message || (existing && existing.message) || ''
    } else if (status === 'unknown') {
      message = terminalSummary || (existing && existing.message) || 'Call ended; result unavailable.'
    } else {
      message = terminalSummary || (existing && existing.message) || ''
    }
    const artifacts = details.artifacts
    const done = {
      key: historyKey,
      runKey: key,
      historyId,
      tool_id: id,
      name,
      tool,
      kind: runKind(tool),
      status,
      durationMs,
      sizeBytes: failed || status === 'unknown' ? null : outputSize(details.result),
      jobId: artifacts.jobId,
      projectDir: artifacts.projectDir,
      outputPath: failed ? null : artifacts.outputPath,
      mediaLine: failed ? null : artifacts.mediaLine,
      reviewCardPath: failed ? null : artifacts.reviewCardPath,
      previewDirective: failed ? null : artifacts.previewDirective,
      playsInline: failed ? null : artifacts.playsInline,
      artifactSha256: failed ? null : artifacts.artifactSha256,
      clips: failed ? [] : artifacts.clips,
      message,
      finishedAt: now
    }
    return {
      active,
      recent: capPerKind([done, ...prev.recent.filter(r => r.historyId !== historyId)]),
      finished: [key, ...finished.filter(k => k !== key)].slice(0, MAX_FINISHED),
      nextHistoryId: existing ? nextHistoryId : nextHistoryId + 1
    }
  }
  return prev
}
// --- reducer:end ---

const FLASH_MS = 5000
const TICK_INTERVAL_MS = 10_000
const PANE_ID = 'kinocut-renders'

const PANE_STYLE_ID = 'kinocut-studio-styles'

function ensureKinocutStyles() {
  if (typeof document === 'undefined' || !document.head || typeof document.getElementById !== 'function') return
  if (document.getElementById(PANE_STYLE_ID)) return
  const el = document.createElement('style')
  el.id = PANE_STYLE_ID
  el.textContent = PANE_STYLE
  document.head.appendChild(el)
}

function formatOutputSize(bytes) {
  if (bytes === null || bytes === undefined) return ''
  if (bytes < 1024) return `${Math.round(bytes)} B`
  if (bytes < 1024 ** 2) return `${(bytes / 1024).toFixed(1)} KiB`
  return `${(bytes / 1024 ** 2).toFixed(1)} MiB`
}

function formatMediaClock(seconds, fps = 24) {
  if (typeof seconds !== 'number' || !Number.isFinite(seconds) || seconds < 0) return '00:00:00:00'
  const whole = Math.floor(seconds)
  const rate = Number.isFinite(fps) && fps > 0 ? fps : 24
  const pad = n => String(n).padStart(2, '0')
  return `${pad(Math.floor(whole / 3600))}:${pad(Math.floor((whole % 3600) / 60))}:${pad(whole % 60)}:${pad(Math.floor((seconds - whole) * rate))}`
}

const TOOL_LABELS = {
  video_export: 'Video export',
  video_quality_check: 'Quality check',
  video_release_checkpoint: 'Release checkpoint',
  video_trim: 'Trim cut',
  video_merge: 'Merge cuts',
  video_probe: 'Inspect media',
  video_repurpose: 'Repurpose pack',
  video_shorts: 'Shorts cut'
}

function humanizeToolName(raw) {
  if (typeof raw !== 'string' || !raw) return 'Media operation'
  if (TOOL_LABELS[raw]) return TOOL_LABELS[raw]
  const clean = raw.replace(/^video_/, '').replace(/_/g, ' ').trim()
  return clean ? clean.charAt(0).toUpperCase() + clean.slice(1) : raw
}

function formatMediaSeconds(seconds) {
  if (typeof seconds !== 'number' || !Number.isFinite(seconds) || seconds < 0) return ''
  const mins = Math.floor(seconds / 60)
  const secs = seconds - mins * 60
  return mins > 0 ? `${mins}:${secs.toFixed(1).padStart(4, '0')}` : `${secs.toFixed(1)} s`
}

function finalExportPath(inputPath) {
  if (typeof inputPath !== 'string' || !inputPath) return 'output-final.mp4'
  const dot = inputPath.lastIndexOf('.')
  const slash = Math.max(inputPath.lastIndexOf('/'), inputPath.lastIndexOf('\\'))
  if (dot > slash) return `${inputPath.slice(0, dot)}-final.mp4`
  return `${inputPath}-final.mp4`
}

function createStore(ctx) {
  const storage =
    ctx.storage && typeof ctx.storage.get === 'function' && typeof ctx.storage.set === 'function'
      ? ctx.storage
      : null
  let initial = initialRenders()
  if (storage) {
    try {
      initial = hydrateRenders(storage.get(STORAGE_KEY, null))
    } catch {
      initial = initialRenders()
    }
  }
  let state = { renders: initial, flash: null }
  let cancelFlash = null
  let cancelTick = null
  const listeners = new Set()
  const emit = () => listeners.forEach(fn => fn())
  const persist = nextRenders => {
    if (!storage) return
    try {
      storage.set(STORAGE_KEY, serializeRenders(nextRenders))
    } catch {
      // Ignore storage quota or serialization errors.
    }
  }
  const clearFlash = () => {
    if (cancelFlash) cancelFlash()
    cancelFlash = null
  }
  const clearTick = () => {
    if (cancelTick) cancelTick()
    cancelTick = null
  }
  if (typeof ctx.setInterval === 'function') {
    cancelTick = ctx.setInterval(() => {
      if (Object.keys(state.renders.active).length === 0) return
      const renders = reduceRenders(state.renders, { type: 'tick', now: Date.now() })
      if (renders !== state.renders) {
        state = { ...state, renders }
        emit()
      }
    }, TICK_INTERVAL_MS)
  }
  ctx.onDispose(() => {
    clearFlash()
    clearTick()
    listeners.clear()
  })
  return {
    get: () => state,
    subscribe(fn) {
      listeners.add(fn)
      return () => listeners.delete(fn)
    },
    dismiss(key) {
      const renders = reduceRenders(state.renders, { type: 'dismiss', key, now: Date.now() })
      if (renders === state.renders) return
      state = { ...state, renders }
      emit()
    },
    dispatch(type, payload, scope) {
      const renders = reduceRenders(state.renders, { type, payload, scope, now: Date.now() })
      if (renders === state.renders) return
      if (renders.recent !== state.renders.recent) persist(renders)
      let flash = state.flash
      if (type === 'complete') {
        const latest = renders.recent[0]
        if (latest) {
          flash = { tool: latest.tool, status: latest.status, failed: latest.status === 'failed' }
          clearFlash()
          if (typeof ctx.setTimeout === 'function') {
            cancelFlash = ctx.setTimeout(() => {
              cancelFlash = null
              state = { ...state, flash: null }
              emit()
            }, FLASH_MS)
          }
          if (latest.kind === 'render' && ctx.pet && typeof ctx.pet.say === 'function') {
            const petLine =
              latest.status === 'done'
                ? `Finished ${humanizeToolName(latest.tool)}`
                : latest.status === 'failed'
                  ? `Failed ${humanizeToolName(latest.tool)}`
                  : null
            if (petLine) {
              try {
                ctx.pet.say(petLine, { id: 'kinocut-render', ttlMs: 5000 })
              } catch {
                // Ignore pet surface errors.
              }
            }
          }
        }
      }
      state = { renders, flash }
      emit()
    }
  }
}

function useStore(store) {
  const [snap, setSnap] = useState(store.get())
  useEffect(() => {
    setSnap(store.get())
    return store.subscribe(() => setSnap(store.get()))
  }, [store])
  return snap
}

const PANE_STYLE = `
.kinocut-pane,.kinocut-media-card-wrap{--kc-display:'Space Grotesk','Plus Jakarta Sans',system-ui,sans-serif;--kc-radius:8px;--kc-radius-sm:5px;--kc-alpha:16%;--kc-blur:10px;--kc-sat:155%;--kc-cyan:color-mix(in srgb,cyan 72%,mediumturquoise);--kc-amber:color-mix(in srgb,gold 84%,khaki);--kc-magenta:color-mix(in srgb,deeppink 72%,hotpink);--kc-mint:mediumaquamarine;--kc-void:color-mix(in srgb,black 94%,darkslategray);--kc-surface:color-mix(in srgb,black 86%,darkslateblue);--kc-ink:whitesmoke;--kc-muted:silver;--kc-accent:var(--kc-cyan);--kc-line:color-mix(in srgb,aliceblue 14%,transparent);--kc-line-strong:color-mix(in srgb,var(--kc-accent) 44%,transparent);--kc-plate:radial-gradient(ellipse 72% 46% at 16% 14%,color-mix(in srgb,darkturquoise 18%,transparent),transparent 60%),radial-gradient(ellipse 64% 48% at 86% 18%,color-mix(in srgb,dodgerblue 14%,transparent),transparent 60%),radial-gradient(ellipse 64% 46% at 82% 82%,color-mix(in srgb,gold 10%,transparent),transparent 62%);--kc-spec:color-mix(in srgb,white 18%,transparent)}
.kinocut-pane[data-kc-theme='silver-halide'],.kinocut-media-card-wrap[data-kc-theme='silver-halide']{--kc-radius:8px;--kc-radius-sm:5px;--kc-void:color-mix(in srgb,black 94%,darkslategray);--kc-surface:color-mix(in srgb,black 86%,slategray);--kc-ink:aliceblue;--kc-muted:gainsboro;--kc-accent:paleturquoise;--kc-line:color-mix(in srgb,paleturquoise 18%,transparent);--kc-plate:radial-gradient(ellipse 76% 46% at 16% 14%,color-mix(in srgb,powderblue 18%,transparent),transparent 62%),radial-gradient(ellipse 64% 48% at 86% 80%,color-mix(in srgb,darkturquoise 12%,transparent),transparent 62%)}
.kinocut-pane[data-kc-theme='silver-halide'][data-kc-mode='light'],.kinocut-media-card-wrap[data-kc-theme='silver-halide'][data-kc-mode='light']{--kc-void:color-mix(in srgb,aliceblue 92%,white);--kc-surface:color-mix(in srgb,white 96%,azure);--kc-ink:color-mix(in srgb,black 90%,darkslategray);--kc-muted:darkslategray;--kc-accent:darkcyan;--kc-cyan:darkcyan;--kc-amber:darkgoldenrod;--kc-magenta:crimson;--kc-mint:seagreen;--kc-line:color-mix(in srgb,darkslategray 20%,transparent);--kc-spec:color-mix(in srgb,white 84%,transparent);--kc-plate:radial-gradient(ellipse 74% 46% at 16% 14%,color-mix(in srgb,powderblue 34%,transparent),transparent 62%),radial-gradient(ellipse 64% 48% at 86% 82%,color-mix(in srgb,aliceblue 50%,transparent),transparent 60%)}
.kinocut-pane[data-kc-theme='ecn2-bath'],.kinocut-media-card-wrap[data-kc-theme='ecn2-bath']{--kc-radius:8px;--kc-radius-sm:5px;--kc-void:color-mix(in srgb,black 95%,midnightblue);--kc-surface:color-mix(in srgb,black 88%,darkslategray);--kc-ink:aliceblue;--kc-muted:lightsteelblue;--kc-accent:var(--kc-cyan);--kc-line:color-mix(in srgb,aliceblue 15%,transparent);--kc-plate:radial-gradient(ellipse 72% 46% at 16% 14%,color-mix(in srgb,darkturquoise 20%,transparent),transparent 60%),radial-gradient(ellipse 64% 44% at 86% 18%,color-mix(in srgb,steelblue 20%,transparent),transparent 60%),radial-gradient(ellipse 64% 50% at 84% 78%,color-mix(in srgb,gold 10%,transparent),transparent 62%)}
.kinocut-pane[data-kc-theme='ecn2-bath'][data-kc-mode='light'],.kinocut-media-card-wrap[data-kc-theme='ecn2-bath'][data-kc-mode='light']{--kc-void:color-mix(in srgb,aliceblue 92%,ghostwhite);--kc-surface:color-mix(in srgb,white 97%,aliceblue);--kc-ink:color-mix(in srgb,black 90%,teal);--kc-muted:darkslategray;--kc-accent:darkcyan;--kc-cyan:darkcyan;--kc-amber:darkgoldenrod;--kc-magenta:crimson;--kc-mint:seagreen;--kc-line:color-mix(in srgb,teal 20%,transparent);--kc-spec:color-mix(in srgb,white 84%,transparent);--kc-plate:radial-gradient(ellipse 70% 48% at 18% 16%,color-mix(in srgb,mediumturquoise 18%,transparent),transparent 62%),radial-gradient(ellipse 62% 44% at 84% 76%,color-mix(in srgb,khaki 24%,transparent),transparent 60%)}
.kinocut-pane[data-kc-theme='safelight-fixer'],.kinocut-media-card-wrap[data-kc-theme='safelight-fixer']{--kc-radius:8px;--kc-radius-sm:5px;--kc-void:color-mix(in srgb,black 94%,maroon);--kc-surface:color-mix(in srgb,black 86%,darkred);--kc-ink:lavenderblush;--kc-muted:gainsboro;--kc-accent:color-mix(in srgb,deeppink 58%,crimson);--kc-line:color-mix(in srgb,hotpink 22%,transparent);--kc-plate:radial-gradient(ellipse 72% 48% at 86% 14%,color-mix(in srgb,crimson 24%,transparent),transparent 62%),radial-gradient(ellipse 64% 46% at 14% 84%,color-mix(in srgb,maroon 26%,transparent),transparent 62%)}
.kinocut-pane[data-kc-theme='safelight-fixer'][data-kc-mode='light'],.kinocut-media-card-wrap[data-kc-theme='safelight-fixer'][data-kc-mode='light']{--kc-void:color-mix(in srgb,snow 96%,lavenderblush);--kc-surface:color-mix(in srgb,white 98%,snow);--kc-ink:color-mix(in srgb,black 90%,maroon);--kc-muted:dimgray;--kc-accent:crimson;--kc-cyan:darkcyan;--kc-amber:darkgoldenrod;--kc-magenta:crimson;--kc-mint:seagreen;--kc-line:color-mix(in srgb,crimson 18%,transparent);--kc-spec:color-mix(in srgb,white 84%,transparent);--kc-plate:radial-gradient(ellipse 70% 48% at 86% 14%,color-mix(in srgb,crimson 10%,transparent),transparent 60%),radial-gradient(ellipse 62% 46% at 14% 82%,color-mix(in srgb,lavenderblush 40%,transparent),transparent 62%)}
.kinocut-pane[data-kc-density='translucent'],.kinocut-media-card-wrap[data-kc-density='translucent']{--kc-alpha:10%;--kc-blur:6px;--kc-sat:145%}
.kinocut-pane[data-kc-density='balanced'],.kinocut-media-card-wrap[data-kc-density='balanced']{--kc-alpha:16%;--kc-blur:10px;--kc-sat:155%}
.kinocut-pane[data-kc-density='dense'],.kinocut-media-card-wrap[data-kc-density='dense']{--kc-alpha:28%;--kc-blur:16px;--kc-sat:165%}
.kinocut-pane{background:transparent;color:var(--kc-ink);border-radius:var(--kc-radius)}
.kinocut-bezel{position:relative;border-radius:var(--kc-radius)}
.kinocut-pane .kinocut-result,.kinocut-bezel-core,.kinocut-media-card{position:relative;isolation:isolate;overflow:visible;border:1px solid var(--kc-line);border-radius:var(--kc-radius);background:color-mix(in srgb,var(--kc-surface) var(--kc-alpha),transparent);backdrop-filter:blur(var(--kc-blur)) saturate(var(--kc-sat));-webkit-backdrop-filter:blur(var(--kc-blur)) saturate(var(--kc-sat));box-shadow:inset 0 1px 0 var(--kc-spec),0 10px 28px color-mix(in srgb,black 24%,transparent);padding:10px 12px;color:var(--kc-ink)}
.kinocut-media-card-wrap{display:flex;flex-direction:column;height:100%;min-height:0}
.kinocut-media-card-wrap>.kinocut-bezel{display:flex;flex-direction:column;flex:1;min-height:0}
.kinocut-media-card{display:flex;flex-direction:column;flex:1;min-height:0;padding:12px;background-color:color-mix(in srgb,var(--kc-void) 58%,transparent);background-image:var(--kc-plate)}
.kinocut-card-body{display:flex;flex-direction:column;flex:1;gap:10px;min-width:0;min-height:0}
.kinocut-media-stage{position:relative;display:flex;flex:1;min-height:0;align-items:center;justify-content:center;border-radius:var(--kc-radius-sm);overflow:hidden;border:1px solid var(--kc-line);background:color-mix(in srgb,black 86%,var(--kc-void));box-shadow:0 16px 40px color-mix(in srgb,black 34%,transparent)}
.kinocut-video-fit{position:relative;display:flex;width:calc(100% - 64px);margin:0 32px;height:100%;max-width:100%;min-height:0;line-height:0}
.kinocut-video-fit video{display:block;width:100%;height:100%;max-width:100%;max-height:none;object-fit:cover}
.kinocut-film-rail{position:absolute;top:0;bottom:0;width:32px;z-index:6;pointer-events:none;display:flex;align-items:center;justify-content:center;background:linear-gradient(90deg,color-mix(in srgb,black 96%,var(--kc-void)),color-mix(in srgb,black 94%,var(--kc-void)));border-color:var(--kc-line);border-style:solid;border-width:0}
.kinocut-film-rail.rail-l{left:0;border-right-width:1px}
.kinocut-film-rail.rail-r{right:0;border-left-width:1px;background:linear-gradient(270deg,color-mix(in srgb,black 96%,var(--kc-void)),color-mix(in srgb,black 94%,var(--kc-void)))}
.kinocut-pane[data-kc-mode='light'] .kinocut-film-rail,.kinocut-media-card-wrap[data-kc-mode='light'] .kinocut-film-rail{background:color-mix(in srgb,aliceblue 95%,slategray)}
.kinocut-sprocket-track{position:absolute;top:8px;bottom:8px;width:14px;overflow:hidden;display:flex;flex-direction:column;align-items:center;justify-content:space-between}
.kinocut-film-rail.rail-l .kinocut-sprocket-track{left:2px}
.kinocut-film-rail.rail-r .kinocut-sprocket-track{right:2px}
.kinocut-sprocket-slot{flex:0 0 11px;width:8px;border-radius:2px;background:color-mix(in srgb,black 72%,transparent);border:1px solid color-mix(in srgb,white 28%,transparent)}
.kinocut-media-card-wrap[data-kc-mode='light'] .kinocut-sprocket-slot{background:color-mix(in srgb,aliceblue 92%,white);border-color:color-mix(in srgb,slategray 46%,transparent)}
.kinocut-rail-edge{position:relative;z-index:2;writing-mode:vertical-rl;transform:rotate(180deg);font:400 8.5px/1 'JetBrains Mono','SF Mono',ui-monospace,'Menlo','Consolas',monospace;letter-spacing:.14em;color:color-mix(in srgb,var(--kc-accent) 88%,transparent);white-space:nowrap}
.kinocut-film-rail.rail-l .kinocut-rail-edge{margin-left:14px}
.kinocut-film-rail.rail-r .kinocut-rail-edge{margin-right:14px}
.kinocut-gate-optics{position:absolute;inset:10px 12px 58px 12px;z-index:5;pointer-events:none;color:var(--kc-accent);display:flex;align-items:center;justify-content:center}
.kinocut-gate-optics .kinocut-reticle-svg{width:100%;height:100%;display:block}
.kinocut-gate-hud{position:absolute;top:8px;left:50%;transform:translateX(-50%);font:400 10.5px/1 'JetBrains Mono','SF Mono',ui-monospace,'Menlo','Consolas',monospace;letter-spacing:.1em;color:var(--kc-ink);background:color-mix(in srgb,var(--kc-void) 62%,transparent);backdrop-filter:blur(8px) saturate(160%);-webkit-backdrop-filter:blur(8px) saturate(160%);padding:4px 9px;border-radius:6px;box-shadow:inset 0 0 0 1px var(--kc-line);white-space:nowrap}
.kinocut-gate-hud[data-cropped='true']{top:6px;left:8px;transform:none;font-size:9.5px;letter-spacing:.06em;padding:3px 7px}
.kinocut-bath-code{font:600 11px/1 'JetBrains Mono','SF Mono',ui-monospace,'Menlo','Consolas',monospace;color:var(--kc-cyan);letter-spacing:.08em;padding:3px 5px;border:1px solid color-mix(in srgb,var(--kc-cyan) 42%,transparent);border-radius:4px}
.kinocut-safe-label{position:absolute;font:500 9.5px/1 'JetBrains Mono','SF Mono',ui-monospace,'Menlo','Consolas',monospace;letter-spacing:.08em;color:var(--kc-ink);background:color-mix(in srgb,var(--kc-void) 72%,transparent);border:1px solid color-mix(in srgb,var(--kc-accent) 44%,transparent);padding:2px 5px;border-radius:4px;white-space:nowrap}
.kinocut-vp-dock{position:absolute;left:0;right:0;bottom:0;z-index:8;display:flex;align-items:center;gap:8px;padding:7px 12px;border-radius:0;border-top:1px solid var(--kc-line-strong);background:color-mix(in srgb,var(--kc-void) 40%,transparent);backdrop-filter:blur(8px) saturate(180%);-webkit-backdrop-filter:blur(8px) saturate(180%);box-shadow:inset 0 1px 0 var(--kc-spec);line-height:1}
.kinocut-vp-btn{min-height:32px;min-width:54px;padding:4px 10px;border-radius:var(--kc-radius-sm);border:1px solid var(--kc-line-strong);background:color-mix(in srgb,var(--kc-accent) 20%,color-mix(in srgb,var(--kc-void) 74%,transparent));color:var(--kc-ink);font-size:11px;font-weight:600;cursor:pointer}
.kinocut-vp-btn:hover{background:color-mix(in srgb,var(--kc-accent) 26%,color-mix(in srgb,var(--kc-void) 76%,transparent))}
.kinocut-vp-bar{-webkit-appearance:none;appearance:none;flex:1;min-width:60px;height:4px;border-radius:2px;background:color-mix(in srgb,black 92%,transparent);box-shadow:0 0 0 1px color-mix(in srgb,whitesmoke 80%,transparent);cursor:pointer}
.kinocut-vp-bar::-webkit-slider-thumb{-webkit-appearance:none;appearance:none;width:16px;height:16px;border-radius:50%;background:radial-gradient(circle,var(--kc-accent) 28%,var(--kc-void) 32%);border:1.5px solid var(--kc-accent);cursor:grab}
.kinocut-vp-bar::-moz-range-thumb{width:16px;height:16px;border-radius:50%;background:radial-gradient(circle,var(--kc-accent) 28%,var(--kc-void) 32%);border:1.5px solid var(--kc-accent);cursor:grab}
.kinocut-vp-time{font-family:'JetBrains Mono','SF Mono',ui-monospace,'Menlo','Consolas',monospace;font-weight:400;font-size:11px;font-variant-numeric:tabular-nums;-webkit-font-smoothing:antialiased;color:var(--kc-ink);background:color-mix(in srgb,var(--kc-void) 66%,transparent);padding:4px 8px;border-radius:var(--kc-radius-sm);min-width:142px;text-align:center;white-space:nowrap}
.kinocut-side-dock{display:flex;flex-direction:column;gap:9px;min-width:0;padding:4px 2px 2px;border:0;background:transparent;box-shadow:none}
.kinocut-section{display:flex;flex-direction:column;gap:6px}
.kinocut-section-title{margin:0;padding:0 2px}
.kinocut-deck-bottom{display:flex;flex-wrap:wrap;align-items:center;justify-content:space-between;gap:10px}
.kinocut-facts{display:flex;flex-wrap:wrap;gap:6px}
.kinocut-fact-chip{padding:4px 8px;border-radius:var(--kc-radius-sm);border:1px solid var(--kc-line);background:color-mix(in srgb,var(--kc-surface) 38%,transparent);font-family:var(--ui-font-sans,-apple-system,BlinkMacSystemFont,sans-serif);font-weight:500;font-variant-numeric:tabular-nums;font-size:11px;color:var(--kc-ink);white-space:nowrap}
.kinocut-fact-chip[data-verified='true']{border-color:color-mix(in srgb,var(--kc-amber) 56%,transparent);color:var(--kc-amber)}
.kinocut-muted{color:var(--kc-muted)}
.kinocut-pane .font-mono,.kinocut-media-card-wrap .font-mono{font-family:'JetBrains Mono','Menlo','SF Mono','Consolas',monospace;font-weight:400}
.kinocut-crest{display:block;flex-shrink:0;color:var(--kc-accent)}
.kinocut-live-led{display:inline-block;width:6px;height:6px;border-radius:50%;flex-shrink:0;background:color-mix(in srgb,var(--kc-muted) 55%,transparent)}
.kinocut-live-led[data-live='true']{background:var(--kc-mint);box-shadow:0 0 8px var(--kc-mint)}
.kinocut-live-led[data-stale='true']{background:var(--kc-muted);box-shadow:none}
.kinocut-pane[data-kc-solid='true'],.kinocut-media-card-wrap[data-kc-solid='true'] .kinocut-media-card{background-image:none;background-color:var(--kc-void)}
.kinocut-media-card-wrap[data-kc-solid='true'] .kinocut-film-rail,.kinocut-media-card-wrap[data-kc-solid='true'] .kinocut-gate-optics{display:none}
.kinocut-media-card-wrap[data-kc-solid='true'] .kinocut-video-fit{width:100%;margin:0}
.kinocut-pane[data-kc-solid='true'] .kinocut-result,.kinocut-pane[data-kc-solid='true'] .kinocut-bezel-core,.kinocut-media-card-wrap[data-kc-solid='true'] .kinocut-media-card,.kinocut-media-card-wrap[data-kc-solid='true'] .kinocut-vp-dock,.kinocut-media-card-wrap[data-kc-solid='true'] .kinocut-vp-time,.kinocut-media-card-wrap[data-kc-solid='true'] .kinocut-gate-hud,.kinocut-media-card-wrap[data-kc-solid='true'] .kinocut-side-dock{background:var(--kc-surface);backdrop-filter:none;-webkit-backdrop-filter:none;box-shadow:none}
.kinocut-controls-stack{display:flex;flex-direction:column;gap:6px}
.kinocut-theme-bar{display:flex;flex-wrap:wrap;align-items:center;gap:4px}
.kinocut-controls-stack .kinocut-theme-bar{display:flex;width:100%}.kinocut-controls-stack .kinocut-action{flex:1 1 0;text-align:center}
.kinocut-pane .kinocut-result:focus-visible,.kinocut-action:focus-visible,.kinocut-more>summary:focus-visible{outline:2px solid var(--kc-accent);outline-offset:2px}
.kinocut-failed{color:var(--kc-magenta)}
.kinocut-action{min-height:36px;font-size:.74rem;padding:4px 10px;border-radius:var(--kc-radius-sm);border:1px solid var(--kc-line);background:color-mix(in srgb,var(--kc-surface) 38%,transparent);color:var(--kc-muted);cursor:pointer;transition:border-color 140ms ease,color 140ms ease,background 140ms ease}
.kinocut-action:hover:not(:disabled){border-color:var(--kc-accent);color:var(--kc-ink)}
.kinocut-action[data-active='true']{border-color:var(--kc-accent);background:color-mix(in srgb,var(--kc-accent) 20%,transparent);color:var(--kc-ink);font-weight:600}
.kinocut-primary-cta{min-height:40px;padding:6px 18px;font-size:.82rem;font-weight:600;border-color:var(--kc-accent);background:color-mix(in srgb,var(--kc-accent) 22%,transparent);color:var(--kc-ink)}
.kinocut-primary-cta:hover:not(:disabled){background:color-mix(in srgb,var(--kc-accent) 32%,transparent)}
.kinocut-action:disabled{opacity:.5;cursor:default}
.kinocut-more{position:relative;display:inline-block}
.kinocut-more>summary{list-style:none;display:inline-flex;align-items:center;min-height:36px;padding:4px 10px;border-radius:var(--kc-radius-sm);border:1px solid var(--kc-line);background:color-mix(in srgb,var(--kc-surface) 30%,transparent);color:var(--kc-muted);font-size:.74rem;cursor:pointer}
.kinocut-more>summary::-webkit-details-marker{display:none}
.kinocut-more-menu{position:absolute;right:0;bottom:calc(100% + 4px);z-index:20;display:flex;flex-direction:column;gap:4px;min-width:136px;padding:6px;border-radius:var(--kc-radius-sm);border:1px solid var(--kc-line);background:var(--kc-surface);box-shadow:0 10px 24px color-mix(in srgb,black 34%,transparent)}
.kinocut-statusbar-chip{display:inline-flex;align-items:center;gap:5px;padding:1px 6px;border-radius:3px;border:0;background:transparent;font-size:.6875rem;color:var(--ui-text-primary);cursor:pointer}
.kinocut-pane .kinocut-progress{display:block;width:100%;height:6px;margin-block:5px 2px;-webkit-appearance:none;appearance:none;border:1px solid var(--kc-line);border-radius:var(--kc-radius-sm);overflow:hidden;background:color-mix(in srgb,var(--kc-accent) 14%,transparent)}
.kinocut-pane .kinocut-progress::-webkit-progress-bar{background:transparent;border-radius:var(--kc-radius-sm)}
.kinocut-pane .kinocut-progress::-webkit-progress-value{background:var(--kc-accent);border-radius:var(--kc-radius-sm)}
.kinocut-pane .kinocut-progress::-moz-progress-bar{background:var(--kc-accent);border-radius:var(--kc-radius-sm)}
@media (prefers-reduced-transparency:reduce){.kinocut-pane,.kinocut-media-card{background-image:none!important}.kinocut-film-rail,.kinocut-gate-optics{display:none!important}.kinocut-video-fit{width:100%!important;margin:0!important}.kinocut-pane .kinocut-result,.kinocut-bezel-core,.kinocut-media-card,.kinocut-vp-dock,.kinocut-vp-time,.kinocut-gate-hud,.kinocut-side-dock,.kinocut-action,.kinocut-action[data-active='true'],.kinocut-vp-btn,.kinocut-more>summary{background:Canvas!important;color:CanvasText!important;backdrop-filter:none!important;-webkit-backdrop-filter:none!important}}
@media (prefers-reduced-motion:reduce){.kinocut-pane *,.kinocut-media-card-wrap *{animation:none!important;transition:none!important}}
@media (forced-colors:active){.kinocut-pane,.kinocut-media-card{background-image:none!important}.kinocut-film-rail,.kinocut-gate-optics{display:none!important}.kinocut-video-fit{width:100%!important;margin:0!important}.kinocut-bezel,.kinocut-pane .kinocut-result,.kinocut-bezel-core,.kinocut-media-card,.kinocut-vp-dock,.kinocut-vp-time,.kinocut-gate-hud,.kinocut-side-dock{background:Canvas!important;color:CanvasText!important;border-color:CanvasText!important;box-shadow:none!important;backdrop-filter:none!important;-webkit-backdrop-filter:none!important}.kinocut-action,.kinocut-action[data-active='true'],.kinocut-vp-btn,.kinocut-more>summary{background:ButtonFace!important;color:ButtonText!important;border-color:ButtonText!important;box-shadow:none!important;backdrop-filter:none!important;-webkit-backdrop-filter:none!important}.kinocut-live-led[data-live='true']{box-shadow:none!important}}
`

function ProgressBar({ tool, percent }) {
  const label = `${tool} progress`
  if (percent === null) {
    return jsx('div', {
      role: 'progressbar',
      'aria-label': label,
      'aria-valuetext': 'Waiting for a progress update',
      className: 'kinocut-progress'
    })
  }
  const clamped = Math.max(0, Math.min(100, Number(percent)))
  return jsx('div', {
    role: 'progressbar',
    'aria-label': label,
    'aria-valuemin': 0,
    'aria-valuemax': 100,
    'aria-valuenow': clamped,
    className: 'kinocut-progress',
    children: jsx('div', {
      style: {
        width: `${clamped}%`,
        height: '100%',
        background: 'var(--kc-accent)',
        borderRadius: 'inherit',
        transition: 'width 180ms ease'
      }
    })
  })
}

function renderFailureCause(message) {
  const retryStart = message.lastIndexOf('; retry with ')
  if (retryStart === -1) return message
  const retry = message.slice(retryStart)
  const hasInvocation = retry.endsWith(' (MCP)') || (retry.includes(' (MCP) / ') && retry.endsWith(' (CLI)'))
  return hasInvocation ? jsxs('details', {
    children: [jsx('summary', { children: message.slice(0, retryStart) }), message.slice(retryStart + 2)]
  }) : message
}

const STATUS_LABELS = {
  failed: 'Failed',
  queued: 'Queued',
  submitted: 'Submitted',
  running: 'Running',
  stale: 'Stale (no recent updates)',
  unknown: 'Ended (result unavailable)',
  done: 'Finished'
}

function pathBasename(p) {
  if (typeof p !== 'string' || !p) return ''
  const parts = p.split(/[\\/]/)
  return parts[parts.length - 1] || p
}

function copyText(ctx, text) {
  if (writeClipboardText) {
    Promise.resolve(writeClipboardText(text)).catch(() => {})
    return
  }
  if (ctx?.os && typeof ctx.os.writeClipboard === 'function') {
    Promise.resolve(ctx.os.writeClipboard(text)).catch(() => {})
    return
  }
  if (typeof host.notify === 'function') {
    host.notify({ kind: 'info', message: text })
  }
}

function buildFileButtons({ ctx, saveFile, path, keyPrefix, showCopy = true }) {
  if (!path) return []
  const buttons = []
  if (showCopy) {
    buttons.push(
      jsx('button', {
        type: 'button',
        className: 'kinocut-action',
        onClick: () => copyText(ctx, path),
        children: 'Copy path'
      }, `${keyPrefix}-copy`)
    )
  }
  if (ctx?.os && typeof ctx.os.revealPath === 'function') {
    buttons.push(
      jsx('button', {
        type: 'button',
        className: 'kinocut-action',
        onClick: () => Promise.resolve(ctx.os.revealPath(path)).catch(() => {}),
        children: 'Reveal'
      }, `${keyPrefix}-reveal`)
    )
  }
  if (typeof saveFile === 'function') {
    buttons.push(
      jsx('button', {
        type: 'button',
        className: 'kinocut-action',
        onClick: () => Promise.resolve(saveFile(path, pathBasename(path))).catch(() => {}),
        children: 'Save copy'
      }, `${keyPrefix}-save`)
    )
  }
  return buttons
}

function submitComposerPrompt(prompt, { sessionId = null, insertOnly = false, ctx = null } = {}) {
  const composer = host.composer
  if (insertOnly && composer && typeof composer.insertText === 'function') {
    const res = composer.insertText(sessionId ?? null, prompt, { mode: 'block' })
    if (typeof composer.focus === 'function') composer.focus(sessionId ?? null)
    return Promise.resolve(res).then(ok => Boolean(ok))
  }
  if (!insertOnly && composer && typeof composer.submit === 'function') {
    try {
      const ok = Boolean(composer.submit(sessionId ?? null, prompt))
      return Promise.resolve(ok)
    } catch {
      return Promise.resolve(false)
    }
  }
  copyText(ctx, prompt)
  return Promise.resolve(false)
}

// A 9:16 caption has three bottom lines, in percent of the picture height, and they differ by design:
//   78  the caption band's bottom edge (y + height below): a conservative keep-out. Its source is
//       unrecorded, and its overlap with a platform's own interface has never been measured.
//   90  where Kinocut draws a vertical caption's ink bottom (`subtitle_anchor_y_pct` in
//       kinocut/validation.py; row 1728 of 1920), which is below the band.
//   92  the bottom of the title-safe box the safe-area check enforces (`title_safe_margin_pct` 0.08; row
//       1766 of 1920). Ink that ends past that row is refused.
// tests/test_desktop_plugin.py pins all three numbers and their order (78 < 90 < 92).
// An entry with `x1` is a line; `dash` is optional and defaults to the dashed stroke of the boxes.
const SAFE_ZONE_RECTS = {
  '9:16': [
    { x: 8, y: 12, width: 84, height: 66, stroke: 'white', opacity: 0.4, label: '9:16 safe' },
    { x: 8, y: 66, width: 84, height: 12, stroke: 'var(--kc-accent, currentColor)', opacity: 0.4, label: 'caption band' },
    { x1: 8, y1: 92, x2: 92, y2: 92, stroke: 'var(--kc-accent, currentColor)', opacity: 0.4, dash: '6 3', label: 'caption check line' }
  ],
  '16:9': [
    { x: 5, y: 5, width: 90, height: 90, stroke: 'white', opacity: 0.4, label: 'action safe' },
    { x: 10, y: 10, width: 80, height: 80, stroke: 'var(--kc-accent, currentColor)', opacity: 0.4, label: 'title safe' }
  ],
  '4:5': [
    { x: 8, y: 8, width: 84, height: 84, stroke: 'white', opacity: 0.4, label: '4:5 safe' },
    { x: 10, y: 72, width: 80, height: 14, stroke: 'var(--kc-accent, currentColor)', opacity: 0.4, label: 'caption band' }
  ],
  '1:1': [
    { x: 8, y: 8, width: 84, height: 84, stroke: 'white', opacity: 0.4, label: '1:1 safe' },
    { x: 10, y: 74, width: 80, height: 14, stroke: 'var(--kc-accent, currentColor)', opacity: 0.4, label: 'caption band' }
  ]
}

const GUIDE_ASPECTS = { '9:16': 9 / 16, '16:9': 16 / 9, '4:5': 4 / 5, '1:1': 1 }

function guideFrameBox(targetRatio, videoAspect) {
  const target = GUIDE_ASPECTS[targetRatio]
  if (!target || !videoAspect || !Number.isFinite(videoAspect) || videoAspect <= 0) {
    return { x: 0, y: 0, w: 100, h: 100 }
  }
  if (Math.abs(target - videoAspect) < 0.02) return { x: 0, y: 0, w: 100, h: 100 }
  if (target < videoAspect) {
    const w = (target / videoAspect) * 100
    return { x: (100 - w) / 2, y: 0, w, h: 100 }
  }
  const h = (videoAspect / target) * 100
  return { x: 0, y: (100 - h) / 2, w: 100, h }
}

function StudioFilmRail({ side, code }) {
  const slots = Array.from({ length: 16 }, (_, idx) => jsx('span', { className: 'kinocut-sprocket-slot' }, `sp-${idx}`))
  return jsxs('div', {
    className: `kinocut-film-rail rail-${side}`,
    'aria-hidden': 'true',
    children: [
      jsx('div', { className: 'kinocut-sprocket-track', children: slots }),
      jsx('span', { className: 'kinocut-rail-edge', children: code })
    ]
  })
}

function SafeZoneOverlay({ ratio, videoAspect }) {
  const guides = SAFE_ZONE_RECTS[ratio]
  if (!guides) return null
  const box = guideFrameBox(ratio, videoAspect)
  const mapX = v => box.x + (v / 100) * box.w
  const mapY = v => box.y + (v / 100) * box.h
  const hasCrop = box.x > 0.2 || box.y > 0.2
  return jsxs('div', {
    style: {
      position: 'absolute',
      left: 0,
      right: 0,
      top: 0,
      bottom: '46px',
      pointerEvents: 'none',
      zIndex: 4
    },
    children: [
      jsxs('svg', {
        viewBox: '0 0 100 100',
        preserveAspectRatio: 'none',
        'aria-hidden': 'true',
        style: {
          position: 'absolute',
          inset: 0,
          width: '100%',
          height: '100%',
          pointerEvents: 'none'
        },
        children: [
          hasCrop
            ? jsxs('g', {
                children: [
                  box.x > 0.2
                    ? jsx('rect', { x: 0, y: 0, width: box.x, height: 100, fill: 'black', fillOpacity: 0.78 }, 'matte-l')
                    : null,
                  box.x > 0.2
                    ? jsx('rect', { x: box.x + box.w, y: 0, width: 100 - box.x - box.w, height: 100, fill: 'black', fillOpacity: 0.78 }, 'matte-r')
                    : null,
                  box.y > 0.2
                    ? jsx('rect', { x: 0, y: 0, width: 100, height: box.y, fill: 'black', fillOpacity: 0.78 }, 'matte-t')
                    : null,
                  box.y > 0.2
                    ? jsx('rect', { x: 0, y: box.y + box.h, width: 100, height: 100 - box.y - box.h, fill: 'black', fillOpacity: 0.78 }, 'matte-b')
                    : null,
                  jsx('rect', {
                    x: box.x,
                    y: box.y,
                    width: box.w,
                    height: box.h,
                    fill: 'none',
                    stroke: 'var(--kc-accent, white)',
                    strokeOpacity: 0.85,
                    strokeWidth: 1.25,
                    vectorEffect: 'non-scaling-stroke'
                  }, 'crop-frame'),
                  ratio === '9:16'
                    ? jsx('rect', {
                        x: mapX(4.5),
                        y: mapY(4.5),
                        width: 0.91 * box.w,
                        height: 0.91 * box.h,
                        fill: 'none',
                        stroke: 'white',
                        strokeOpacity: 0.36,
                        strokeDasharray: '5 3',
                        strokeWidth: 1,
                        vectorEffect: 'non-scaling-stroke'
                      }, 'safe-perimeter')
                    : null
                ]
              }, 'crop-matte')
            : null,
          ...guides.flatMap((g, idx) => {
            const isBand = g.label === 'caption band'
            const backStroke = {
              stroke: 'black',
              strokeOpacity: 0.62,
              strokeWidth: 2.4,
              strokeDasharray: g.dash ?? 'none',
              vectorEffect: 'non-scaling-stroke'
            }
            const stroke = {
              stroke: g.stroke,
              strokeOpacity: isBand ? 0.78 : 0.56,
              strokeWidth: 1.15,
              strokeDasharray: g.dash ?? 'none',
              vectorEffect: 'non-scaling-stroke'
            }
            return typeof g.x1 === 'number'
              ? [
                  jsx('line', { x1: mapX(g.x1), y1: mapY(g.y1), x2: mapX(g.x2), y2: mapY(g.y2), ...backStroke }, `gb-${idx}`),
                  jsx('line', { x1: mapX(g.x1), y1: mapY(g.y1), x2: mapX(g.x2), y2: mapY(g.y2), ...stroke }, `g-${idx}`)
                ]
              : [
                  jsx('rect', {
                    x: mapX(g.x),
                    y: mapY(g.y),
                    width: (g.width / 100) * box.w,
                    height: (g.height / 100) * box.h,
                    fill: 'none',
                    ...backStroke
                  }, `gb-${idx}`),
                  jsx('rect', {
                    x: mapX(g.x),
                    y: mapY(g.y),
                    width: (g.width / 100) * box.w,
                    height: (g.height / 100) * box.h,
                    fill: isBand ? 'black' : 'none',
                    fillOpacity: isBand ? 0.44 : 0,
                    ...stroke
                  }, `g-${idx}`)
                ]
          })
        ]
      }),
      ratio === '9:16'
        ? jsxs('div', {
            'aria-hidden': 'true',
            children: [
              jsx('span', {
                className: 'kinocut-safe-label',
                style: { left: `${box.x + 1.0}%`, top: `${box.y + 1.4}%` },
                children: '9:16 CROP'
              }, 'lbl-crop'),
              jsx('span', {
                className: 'kinocut-safe-label',
                style: { left: `${mapX(10)}%`, top: `${mapY(14)}%` },
                children: 'SAFE ZONE'
              }, 'lbl-safe'),
              jsx('span', {
                className: 'kinocut-safe-label',
                style: { left: `${mapX(50)}%`, top: `${mapY(72)}%`, transform: 'translate(-50%, -50%)' },
                children: 'CAPTION BAND'
              }, 'lbl-band'),
              jsx('span', {
                className: 'kinocut-safe-label',
                style: { left: `${mapX(50)}%`, top: `${mapY(90.6)}%`, transform: 'translate(-50%, -100%)' },
                children: 'CAPTION LIMIT · 92%'
              }, 'lbl-check')
            ]
          }, 'lbls-916')
        : null
    ]
  })
}

function KinocutToolMediaCard({ file, toolName, result, sessionId, fallback, ctx, captureDownload, onOpenStudio, filmThemeStore }) {
  const [url, setUrl] = useState(null)
  const [failed, setFailed] = useState(false)
  const [safeZone, setSafeZone] = useState('off')
  const [videoAspect, setVideoAspect] = useState(null)
  const [playing, setPlaying] = useState(false)
  const [curTime, setCurTime] = useState(0)
  const [duration, setDuration] = useState(0)
  const [actionAck, setActionAck] = useState(null)
  const [submitting, setSubmitting] = useState(false)
  const filmTheme = useFilmThemeState(filmThemeStore)
  const resolvedMode = resolveFilmPolarity(filmTheme.polarity)
  const activeFilmMeta = FILM_THEMES.find(t => t.id === filmTheme.theme) || FILM_THEMES[1]

  useEffect(() => { ensureKinocutStyles() }, [])

  useEffect(() => {
    if (!file || file.kind !== 'video' || typeof file.resolveUrl !== 'function') return
    let alive = true
    setUrl(null)
    setFailed(false)
    setVideoAspect(null)
    Promise.resolve(file.resolveUrl())
      .then(resolved => {
        if (!alive) return
        if (typeof resolved === 'string' && resolved) setUrl(resolved)
        else setFailed(true)
      })
      .catch(() => {
        if (alive) setFailed(true)
      })
    return () => {
      alive = false
    }
  }, [file])

  if (!file || file.kind !== 'video' || typeof file.resolveUrl !== 'function' || failed) {
    return fallback ?? null
  }

  const meta = extractQcMeta(result)
  const tool = shortToolName(toolName)
  const codecLabel =
    ({ h264: 'H.264', hevc: 'H.265', h265: 'H.265', av1: 'AV1', vp9: 'VP9', aac: 'AAC' }[String(meta.codec || '').toLowerCase()] || meta.codec)
  const lufsLabel =
    meta.audioLufs !== null
      ? `${meta.audioLufs < 0 ? '\u2212' + Math.abs(meta.audioLufs).toFixed(1) : meta.audioLufs.toFixed(1)} LUFS`
      : ''
  const facts = [
    formatMediaClock(meta.duration, meta.fps || 24),
    meta.resolution ? String(meta.resolution).replace(/x/i, '\u00d7') : '',
    meta.fps ? `${Number(meta.fps.toFixed(2))} fps` : '',
    codecLabel,
    formatOutputSize(meta.sizeBytes),
    lufsLabel,
    meta.captionQa ? `Captions: ${meta.captionQa}` : '',
    meta.qcVerdict ? `QC: ${meta.qcVerdict}` : ''
  ].filter(Boolean)

  const handleComposerAction = (kind, prompt, insertOnly = false) => {
    if (submitting) return
    setSubmitting(true)
    setActionAck(`${kind}…`)
    submitComposerPrompt(prompt, { sessionId, insertOnly, ctx }).then(ok => {
      setSubmitting(false)
      setActionAck(ok ? (insertOnly ? 'Inserted into composer' : 'Sent') : 'Composer unavailable; copied')
    })
  }

  const shaShort = meta.sha256 ? meta.sha256.replace(/^sha256:/, '').slice(0, 12) : ''
  const approvePrompt =
    `Approve cut ${file.path}${meta.sha256 ? ` (sha256:${meta.sha256})` : ''}. ` +
    `Run video_qc_ops (operation="video_release_checkpoint") on it; ` +
    `if it passes, run video_edit_ops (operation="video_export") to ${finalExportPath(file.path)}.`
  const qcPrompt = `Run video_qc_ops (operation="video_quality_check") on ${file.path} and report the verdict.`
  const recutPrompt = `Re-cut ${file.path}: `
  const fileActions = buildFileButtons({ ctx, saveFile: captureDownload, path: file.path, keyPrefix: 'media' })
  const hasOverflow = fileActions.length > 0 || Boolean(onOpenStudio)

  return jsx('div', {
    className: 'kinocut-media-card-wrap my-2 text-sm',
    'data-kinocut-tool': tool,
    'data-kc-theme': filmTheme.theme,
    'data-kc-mode': resolvedMode,
    'data-kc-density': filmTheme.density,
    'data-kc-solid': filmTheme.solid ? 'true' : 'false',
    children: jsx('div', {
      className: 'kinocut-bezel',
      children: jsxs('div', {
        className: 'kinocut-media-card flex flex-col gap-2',
        children: [
          jsxs('div', {
            className: 'flex flex-wrap items-center justify-between gap-2 px-0.5',
            children: [
              jsxs('div', {
                className: 'flex items-center gap-2 min-w-0',
                children: [
                  jsx(LabCrest, { theme: filmTheme.theme, size: 16 }),
                  jsx('span', { className: 'truncate font-medium', style: { fontFamily: 'var(--kc-display)', fontSize: '14px', fontWeight: 700 }, title: file.path, children: file.name || pathBasename(file.path) }),
                  jsx('span', { className: 'text-xs opacity-70', children: humanizeToolName(tool) })
                ]
              }),
              shaShort
                ? jsx('span', { className: 'kinocut-fact-chip', 'data-verified': 'true', title: meta.sha256, children: 'Verified' })
                : null
            ]
          }),
          jsxs('div', {
            className: 'kinocut-card-body',
            children: [
              jsx('div', {
                className: 'kinocut-media-stage',
                children: url
                  ? [
                      jsx(StudioFilmRail, { side: 'l', code: activeFilmMeta.edge }, 'rail-l'),
                      jsx(StudioFilmRail, { side: 'r', code: '24 FPS · 35MM ◆ 24A' }, 'rail-r'),
                      jsxs('div', {
                        className: 'kinocut-video-fit',
                        children: [
                          jsx('video', {
                            playsInline: true,
                            preload: 'metadata',
                            src: url,
                            onLoadedMetadata: e => {
                              const v = e && e.currentTarget
                              const wrap = v && v.parentElement
                              const cw = wrap && wrap.clientWidth
                              const ch = wrap && wrap.clientHeight
                              if (cw > 0 && ch > 46) setVideoAspect(cw / (ch - 46))
                              else if (v && v.videoWidth > 0 && v.videoHeight > 0) setVideoAspect(v.videoWidth / v.videoHeight)
                              if (v && Number.isFinite(v.duration) && v.duration > 0) setDuration(v.duration)
                            },
                            onSeeked: e => {
                              const wrap = e && e.currentTarget && e.currentTarget.parentElement
                              if (wrap && wrap.clientWidth > 0 && wrap.clientHeight > 46) setVideoAspect(wrap.clientWidth / (wrap.clientHeight - 46))
                            },
                            onTimeUpdate: e => {
                              const v = e && e.currentTarget
                              if (v) setCurTime(v.currentTime || 0)
                            },
                            onPlay: () => setPlaying(true),
                            onPause: () => setPlaying(false)
                          }),
                          jsxs('div', {
                            className: 'kinocut-gate-optics',
                            'aria-hidden': 'true',
                            children: [
                              safeZone === 'off'
                                ? jsx('svg', {
                                    className: 'kinocut-reticle-svg',
                                    viewBox: '0 0 740 400',
                                    preserveAspectRatio: 'xMidYMid meet',
                                    'aria-hidden': 'true',
                                    children: jsx('path', {
                                      d: 'M18.5 42V10h32M689.5 10h32v32M18.5 358v32h32M689.5 390h32v-32',
                                      stroke: 'currentColor',
                                      strokeOpacity: 0.62,
                                      strokeWidth: 1.5,
                                      fill: 'none'
                                    })
                                  }, 'reticle')
                                : null,
                              jsx('span', {
                                className: 'kinocut-gate-hud',
                                'data-cropped': safeZone !== 'off' ? 'true' : 'false',
                                children: `GATE ${safeZone === 'off' ? '1.85:1 · 180°' : safeZone.toUpperCase()} · FRM ${String(Math.floor(curTime * (meta.fps || 24))).padStart(4, '0')} / ${String(Math.max(1, Math.floor((duration > 0 ? duration : meta.duration || 0) * (meta.fps || 24)))).padStart(4, '0')}`
                              }, 'hud')
                            ]
                          }),
                          jsx(SafeZoneOverlay, { ratio: safeZone, videoAspect }),
                          jsxs('div', {
                            className: 'kinocut-vp-dock',
                            children: [
                              jsx('button', {
                                type: 'button',
                                className: 'kinocut-vp-btn',
                                'aria-label': playing ? 'Pause preview' : 'Play preview',
                                onClick: e => {
                                  const wrap = e && e.currentTarget && e.currentTarget.closest('.kinocut-video-fit')
                                  const v = wrap ? wrap.querySelector('video') : null
                                  if (!v) return
                                  if (v.paused && v.play) v.play()
                                  else if (v.pause) v.pause()
                                },
                                children: playing ? 'Pause' : 'Play'
                              }),
                              jsx('input', {
                                type: 'range',
                                className: 'kinocut-vp-bar',
                                'aria-label': 'Preview timeline',
                                min: 0,
                                max: duration > 0 ? duration : meta.duration || 1,
                                step: 0.04,
                                value: curTime,
                                onChange: e => {
                                  const input = e && e.currentTarget
                                  const wrap = input && input.closest('.kinocut-video-fit')
                                  const v = wrap ? wrap.querySelector('video') : null
                                  if (!v || !input) return
                                  const next = Math.max(0, Number(input.value || 0))
                                  v.currentTime = next
                                  setCurTime(next)
                                },
                                onInput: e => {
                                  const input = e && e.currentTarget
                                  const wrap = input && input.closest('.kinocut-video-fit')
                                  const v = wrap ? wrap.querySelector('video') : null
                                  if (!v || !input) return
                                  const next = Math.max(0, Number(input.value || 0))
                                  v.currentTime = next
                                  setCurTime(next)
                                }
                              }),
                              jsx('span', {
                                className: 'kinocut-vp-time',
                                children: `${formatMediaClock(curTime, meta.fps || 24)} / ${formatMediaClock(duration > 0 ? duration : meta.duration || 0, meta.fps || 24)}`
                              })
                            ]
                          })
                        ]
                      }, 'fit')
                    ]
                  : jsx('div', {
                      className: 'flex h-48 w-full items-center justify-center text-xs opacity-70',
                      children: 'Loading studio preview…'
                    })
              }),
              jsxs('div', {
                className: 'kinocut-side-dock',
                children: [
                  facts.length > 0
                    ? jsx('div', {
                        className: 'kinocut-facts',
                        children: facts.map((item, idx) => jsx('span', { className: 'kinocut-fact-chip', children: item }, `fact-${idx}`))
                      })
                    : null,
                  jsxs('div', {
                    className: 'kinocut-deck-bottom',
                    children: [
                      jsxs('div', {
                        className: 'flex items-center gap-2 flex-wrap',
                        children: [
                          jsx('span', { className: 'text-xs kinocut-muted', children: 'Safe area' }),
                          jsx('div', {
                            className: 'kinocut-theme-bar',
                            role: 'group',
                            'aria-label': 'Safe-area guide ratio',
                            children: ['off', '9:16', '16:9', '4:5', '1:1'].map(ratio =>
                              jsx('button', {
                                type: 'button',
                                className: 'kinocut-action',
                                'data-active': safeZone === ratio ? 'true' : 'false',
                                onClick: e => {
                                  const body = e && e.currentTarget && e.currentTarget.closest && e.currentTarget.closest('.kinocut-card-body')
                                  const fit = body && body.querySelector ? body.querySelector('.kinocut-video-fit') : null
                                  if (fit && fit.clientWidth > 0 && fit.clientHeight > 46) setVideoAspect(fit.clientWidth / (fit.clientHeight - 46))
                                  setSafeZone(ratio)
                                },
                                children: ratio === 'off' ? 'Off' : ratio
                              }, `sz-${ratio}`)
                            )
                          })
                        ]
                      }),
                      jsxs('div', {
                        className: 'flex flex-wrap items-center gap-1.5',
                        children: [
                          jsx('button', {
                            type: 'button',
                            className: 'kinocut-action kinocut-primary-cta',
                            'data-active': 'true',
                            disabled: submitting,
                            onClick: () => handleComposerAction(Boolean(shaShort) && tool === 'video_export' ? 'Re-export master' : 'Approve & export', approvePrompt, false),
                            children: Boolean(shaShort) && tool === 'video_export' ? 'Re-export master' : 'Approve & export'
                          }, 'approve'),
                          jsx('button', {
                            type: 'button',
                            className: 'kinocut-action',
                            disabled: submitting,
                            onClick: () => handleComposerAction('Run QC', qcPrompt, false),
                            children: 'Run QC'
                          }, 'qc'),
                          jsx('button', {
                            type: 'button',
                            className: 'kinocut-action',
                            disabled: submitting,
                            onClick: () => handleComposerAction('Re-cut', recutPrompt, true),
                            children: 'Re-cut'
                          }, 'recut'),
                          hasOverflow
                            ? jsxs('details', {
                                className: 'kinocut-more',
                                children: [
                                  jsx('summary', { children: 'More' }),
                                  jsxs('div', {
                                    className: 'kinocut-more-menu',
                                    children: [
                                      ...fileActions,
                                      onOpenStudio
                                        ? jsx('button', {
                                            type: 'button',
                                            className: 'kinocut-action',
                                            onClick: onOpenStudio,
                                            children: 'Open Studio'
                                          }, 'studio')
                                        : null
                                    ]
                                  })
                                ]
                              }, 'more')
                            : null
                        ]
                      })
                    ]
                  }),
                  actionAck
                    ? jsx('span', { role: 'status', className: 'text-xs kinocut-muted', children: actionAck }, 'ack')
                    : null
                ]
              })
            ]
          })
        ]
      })
    })
  })
}

function RecentList({ items, row, ctx, saveFile }) {
  return items.map(r => {
    const statusLabel = STATUS_LABELS[r.status] || 'Ended (result unavailable)'
    const actionButtons = [
      ...buildFileButtons({ ctx, saveFile, path: r.outputPath, keyPrefix: 'out' }),
      ...buildFileButtons({ ctx, saveFile: null, path: r.reviewCardPath, keyPrefix: 'card', showCopy: false }).map(btn =>
        jsx('button', {
          ...btn.props,
          children: 'Reveal card'
        }, btn.key)
      )
    ]
    if (r.reviewCardPath) {
      actionButtons.push(
        jsx('button', {
          type: 'button',
          className: 'kinocut-action',
          onClick: () => copyText(ctx, r.reviewCardPath),
          children: 'Copy card path'
        }, 'copy-card')
      )
    }
    if ((r.status === 'queued' || r.status === 'submitted' || r.status === 'running') && r.jobId && r.projectDir) {
      actionButtons.push(
        jsx('button', {
          type: 'button',
          className: 'kinocut-action',
          onClick: () =>
            submitComposerPrompt(
              `Check status of Kinocut job ${r.jobId} in ${r.projectDir} using video_job_status.`,
              { sessionId: null, ctx }
            ),
          children: 'Check status'
        }, 'job-status')
      )
    }
    const shaShort = r.artifactSha256 ? r.artifactSha256.replace(/^sha256:/, '').slice(0, 12) : ''

    const primaryActions = actionButtons.filter(btn => String(btn.key).endsWith('-reveal'))
    const overflowActions = actionButtons.filter(btn => !String(btn.key).endsWith('-reveal'))
    return row(
      r.key || r.tool_id,
      [
        jsxs(
          'div',
          {
            className: 'flex justify-between gap-2',
            children: [
              jsx('span', { className: 'min-w-0 break-all font-medium', children: humanizeToolName(r.tool) }),
              jsx('span', {
                className: 'whitespace-nowrap text-xs kinocut-muted',
                style: { fontVariantNumeric: 'tabular-nums' },
                children: [formatDuration(r.durationMs), formatOutputSize(r.sizeBytes)].filter(Boolean).join(' · ')
              })
            ]
          },
          'h'
        ),
        jsxs(
          'div',
          {
            className: r.status === 'failed' ? 'kinocut-failed flex flex-wrap items-center gap-2 text-xs' : 'flex flex-wrap items-center gap-2 text-xs kinocut-muted',
            children: [
              jsx('span', { children: statusLabel }, 'lbl'),
              r.jobId ? jsx('span', { className: 'font-mono', children: r.jobId }, 'job') : null,
              r.outputPath ? jsx('span', { className: 'truncate', children: pathBasename(r.outputPath) }, 'out') : null,
              shaShort ? jsx('span', { className: 'kinocut-fact-chip', 'data-verified': 'true', title: r.artifactSha256, children: 'Verified' }, 'sha') : null,
              r.reviewCardPath ? jsx('span', { className: 'truncate', children: pathBasename(r.reviewCardPath) }, 'card') : null
            ]
          },
          's'
        ),
        r.message
          ? jsx('div', {
              className: 'break-words kinocut-muted',
              children: r.status === 'failed' ? renderFailureCause(r.message) : r.message
            }, 'm')
          : null,
        Array.isArray(r.clips) && r.clips.length > 0
          ? jsx('div', {
              className: 'flex flex-col gap-1 pt-1 text-xs',
              children: r.clips.map((clip, idx) => {
                const cpath = clip.outputPath || clip.output || ''
                const cButtons = clip.outputPath
                  ? buildFileButtons({ ctx, saveFile, path: clip.outputPath, keyPrefix: `c-${idx}` })
                  : []
                return jsxs('div', {
                  className: 'flex flex-wrap items-center justify-between gap-1 kinocut-muted',
                  children: [
                    jsx('span', {
                      className: 'font-mono truncate',
                      children: [clip.platform, pathBasename(cpath)].filter(Boolean).join(': ')
                    }),
                    cButtons.length > 0 ? jsx('div', { className: 'flex flex-wrap gap-1', children: cButtons }) : null
                  ]
                }, `clip-${idx}`)
              })
            }, 'clips')
          : null,
        actionButtons.length > 0
          ? jsxs('div', {
              className: 'flex flex-wrap items-center gap-1 pt-1',
              children: [
                ...primaryActions,
                overflowActions.length > 0
                  ? jsxs('details', {
                      className: 'kinocut-more',
                      children: [
                        jsx('summary', { children: 'More' }),
                        jsx('div', { className: 'kinocut-more-menu', children: overflowActions })
                      ]
                    }, 'more')
                  : null
              ]
            }, 'act')
          : null
      ],
      0
    )
  })
}

const FILM_THEME_STORAGE_KEY = 'film-chemistry-theme-v1'
const FILM_THEME_LOCAL_KEY = 'kinocut.desktop.film-theme-v2'
const FILM_THEMES = [
  { id: 'silver-halide', code: '01', label: '01 Calcite', formula: 'Ag · CaCO₃ · Optical Calcite', edge: 'BAY 01 · AG · CALCITE ◆ 24FPS' },
  { id: 'ecn2-bath', code: '02', label: '02 Edit Bay', formula: 'Basalt · Cyan / Amber / Magenta', edge: 'BAY 02 · BASALT ◆ 24FPS' },
  { id: 'safelight-fixer', code: '03', label: '03 Safelight', formula: '650nm · Basalt / Gate Magenta', edge: 'BAY 03 · 650NM · GATE ◆ 24FPS' }
]
/** Bay the B key switches to: Calcite -> Edit Bay -> Safelight -> Calcite. */
const nextFilmThemeId = current => FILM_THEMES[(FILM_THEMES.findIndex(t => t.id === current) + 1) % FILM_THEMES.length].id
const isTypingTarget = target => ['input', 'textarea', 'select'].includes(String(target?.tagName || '').toLowerCase())
const DENSITY_PRESETS = [
  { id: 'translucent', label: 'Translucent' },
  { id: 'balanced', label: 'Balanced' },
  { id: 'dense', label: 'Dense' }
]
const POLARITY_PRESETS = [
  { id: 'dark', label: 'Dark' },
  { id: 'light', label: 'Light' },
  { id: 'auto', label: 'Auto' }
]
const VALID_FILM_THEME_IDS = new Set(FILM_THEMES.map(t => t.id))
const VALID_DENSITY_IDS = new Set(DENSITY_PRESETS.map(d => d.id))
const VALID_POLARITY_IDS = new Set(POLARITY_PRESETS.map(p => p.id))
const DEFAULT_FILM_PREF = { theme: 'ecn2-bath', polarity: 'dark', density: 'balanced', solid: false }

function resolveFilmPolarity(pref) {
  if (pref === 'dark' || pref === 'light') return pref
  if (typeof window !== 'undefined' && typeof window.matchMedia === 'function') {
    try { return window.matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light' } catch {}
  }
  return 'dark'
}
const KC_MARK_BASE = [
  ['path', { d: 'M4 3.5h15.5l2.5 2.5-2.5 2.5H7.5V11L4 7.5z', stroke: 'currentColor', strokeOpacity: 0.88, strokeWidth: 1.15, strokeLinejoin: 'round' }],
  ['path', { d: 'M4 20.5L7.5 17v2.5h12l2.5 2.5-2.5 2.5H4z', stroke: 'currentColor', strokeOpacity: 0.88, strokeWidth: 1.15, strokeLinejoin: 'round' }],
  ['rect', { x: 7.5, y: 4.8, width: 2.2, height: 2.4, rx: 0.4, fill: 'currentColor', fillOpacity: 0.55 }],
  ['rect', { x: 11.5, y: 4.8, width: 2.2, height: 2.4, rx: 0.4, fill: 'currentColor', fillOpacity: 0.55 }],
  ['rect', { x: 15.5, y: 4.8, width: 2.2, height: 2.4, rx: 0.4, fill: 'currentColor', fillOpacity: 0.55 }],
  ['rect', { x: 7.5, y: 20.8, width: 2.2, height: 2.4, rx: 0.4, fill: 'currentColor', fillOpacity: 0.55 }],
  ['rect', { x: 11.5, y: 20.8, width: 2.2, height: 2.4, rx: 0.4, fill: 'currentColor', fillOpacity: 0.55 }],
  ['rect', { x: 15.5, y: 20.8, width: 2.2, height: 2.4, rx: 0.4, fill: 'currentColor', fillOpacity: 0.55 }],
  ['path', { d: 'M4.5 14L19 9.2v9.6z', stroke: 'currentColor', strokeWidth: 1.25, strokeLinejoin: 'round' }],
  ['path', { d: 'M4.5 14H19', stroke: 'var(--kc-cyan,currentColor)', strokeOpacity: 0.9, strokeWidth: 1.05 }],
  ['rect', { x: 19, y: 8.2, width: 3, height: 11.6, rx: 1, stroke: 'currentColor', strokeWidth: 1.15 }],
  ['ellipse', { cx: 23.4, cy: 14, rx: 2.1, ry: 6.4, stroke: 'var(--kc-amber,currentColor)', strokeOpacity: 0.9, strokeWidth: 1.2 }]
]
const CREST_SHAPES = {
  'silver-halide': [...KC_MARK_BASE, ['path', { d: 'M5.9 14L18.4 10.2', stroke: 'var(--kc-cyan,currentColor)', strokeOpacity: 0.55, strokeWidth: 0.9 }]],
  'ecn2-bath': [...KC_MARK_BASE, ['circle', { cx: 23.4, cy: 14, r: 1.2, fill: 'var(--kc-cyan,currentColor)' }]],
  'safelight-fixer': [...KC_MARK_BASE, ['path', { d: 'M4 3.5h15.5M4 24.5h15.5', stroke: 'var(--kc-magenta,currentColor)', strokeOpacity: 0.82, strokeWidth: 1.2 }]]
}
const normalizeFilmPref = (raw, fb = DEFAULT_FILM_PREF) => (!raw || typeof raw !== 'object' ? fb : {
  theme: VALID_FILM_THEME_IDS.has(raw.theme) ? raw.theme : fb.theme,
  polarity: VALID_POLARITY_IDS.has(raw.polarity) ? raw.polarity : fb.polarity,
  density: VALID_DENSITY_IDS.has(raw.density) ? raw.density : fb.density,
  solid: typeof raw.solid === 'boolean' ? raw.solid : fb.solid
})
const readFilmLocalPref = () => { try { return typeof localStorage !== 'undefined' ? JSON.parse(localStorage.getItem(FILM_THEME_LOCAL_KEY) || 'null') : null } catch { return null } }
const writeFilmLocalPref = pref => { try { if (typeof localStorage !== 'undefined') localStorage.setItem(FILM_THEME_LOCAL_KEY, JSON.stringify(pref)) } catch {} }
const sameFilmPref = (a, b) => a.theme === b.theme && a.polarity === b.polarity && a.density === b.density && a.solid === b.solid

function createFilmThemeStore(ctx) {
  let pref = normalizeFilmPref(readFilmLocalPref(), DEFAULT_FILM_PREF)
  const listeners = new Set()
  const emit = () => listeners.forEach(fn => fn())
  const storage = ctx && ctx.storage
  if (storage && typeof storage.get === 'function') {
    Promise.resolve(storage.get(FILM_THEME_STORAGE_KEY)).then(raw => {
      const next = normalizeFilmPref(raw, pref)
      if (!sameFilmPref(next, pref)) { pref = next; writeFilmLocalPref(pref); emit() }
    }).catch(() => {})
  }
  ctx.onDispose(() => listeners.clear())
  return {
    get: () => pref,
    subscribe(fn) { listeners.add(fn); return () => listeners.delete(fn) },
    update(patch) {
      const next = normalizeFilmPref({ ...pref, ...patch }, pref)
      if (sameFilmPref(next, pref)) return
      pref = next
      writeFilmLocalPref(pref)
      if (storage && typeof storage.set === 'function') {
        try { Promise.resolve(storage.set(FILM_THEME_STORAGE_KEY, pref)).catch(() => {}) } catch {}
      }
      emit()
    }
  }
}

function useFilmThemeState(filmThemeStore) {
  const [pref, setPref] = useState(() => (filmThemeStore ? filmThemeStore.get() : DEFAULT_FILM_PREF))
  useEffect(() => {
    if (!filmThemeStore) return undefined
    setPref(filmThemeStore.get())
    return filmThemeStore.subscribe(() => setPref(filmThemeStore.get()))
  }, [filmThemeStore])
  return pref
}

function LabCrest({ theme, size = 20 }) {
  const shapes = CREST_SHAPES[theme] || CREST_SHAPES['ecn2-bath']
  return jsxs('svg', {
    className: 'kinocut-crest',
    viewBox: '0 0 28 28',
    width: size,
    height: size,
    fill: 'none',
    'aria-hidden': 'true',
    children: shapes.map(([tag, props], key) => jsx(tag, props, `s-${key}`))
  })
}

function KinocutWordmark({ height = 13 }) {
  const width = Math.round((height * 4283) / 800)
  return jsx('svg', {
    className: 'kinocut-wordmark',
    viewBox: '0 0 4283 800',
    width,
    height,
    role: 'img',
    'aria-label': 'Kinocut',
    children: jsxs('g', {
      transform: 'translate(-15 750) scale(1 -1)',
      children: [
        jsxs('g', {
          fill: 'currentColor',
          children: [
            jsx('path', { d: 'M65 700H201V407H307L476 700H629L424 351L646 0H490L306 291H201V0H65Z', transform: 'translate(0 0)' }),
            jsx('path', { d: 'M70 700H206V0H70Z', transform: 'translate(651 0)' }),
            jsx('path', { d: 'M65 700H187L499 225H501V700H632V0H510L198 474H196V0H65Z', transform: 'translate(927 0)' }),
            jsx('path', { d: 'M55 115V585L170 700H530L645 585V115L530 0H170ZM458 116 509 167V533L458 584H242L191 533V167L242 116Z', transform: 'translate(1624 0)' })
          ]
        }),
        jsxs('g', {
          fill: 'var(--kc-cyan,var(--kc-accent))',
          children: [
            jsx('path', { d: 'M55 115V585L170 700H512L625 587V480H489V537L442 584H242L191 533V167L242 116H442L489 163V220H625V113L512 0H170Z', transform: 'translate(2324 0)' }),
            jsx('path', { d: 'M65 120V700H201V167L252 116H448L499 167V700H635V120L515 0H185Z', transform: 'translate(2979 0)' }),
            jsx('path', { d: 'M224 585H15V700H569V585H360V0H224Z', transform: 'translate(3679 0)' })
          ]
        })
      ]
    })
  })
}

function RendersPane({ store, ctx, saveFile, filmThemeStore }) {
  const { renders } = useStore(store)
  const filmTheme = useFilmThemeState(filmThemeStore)
  const resolvedMode = resolveFilmPolarity(filmTheme.polarity)
  const activeFilmMeta = FILM_THEMES.find(t => t.id === filmTheme.theme) || FILM_THEMES[1]
  useEffect(() => { ensureKinocutStyles() }, [])
  const setFilmTheme = patch => filmThemeStore && filmThemeStore.update(patch)
  // B switches to the next bay while the pane has focus, the same key as on the review pages and in the
  // Chrome companion. It is a pane handler on purpose: a plugin never listens on the host's window.
  const onBayKey = ev => {
    if ((ev.key !== 'b' && ev.key !== 'B') || ev.metaKey || ev.ctrlKey || ev.altKey || ev.shiftKey || isTypingTarget(ev.target)) return
    setFilmTheme({ theme: nextFilmThemeId(filmTheme.theme) })
  }
  const activeMeta = FILM_THEMES.find(t => t.id === filmTheme.theme) || FILM_THEMES[1]
  const active = Object.values(renders.active)
  const hasLiveRun = active.some(a => !a.stale)
  const now = Date.now()
  const row = (key, children, tabIndex, isActive = false) =>
    jsx('div', {
      className: 'kinocut-bezel',
      children: jsxs('div', {
        className: 'kinocut-result flex flex-col gap-1', 'data-kc-active': String(isActive), tabIndex,
        children
      })
    }, key)
  const themeBtn = (label, activeOn, onClick, key) => jsx('button', {
    type: 'button', className: 'kinocut-action', 'data-active': String(activeOn), 'aria-pressed': activeOn, onClick, children: label
  }, key)
  const heading = text => jsx('h3', { className: 'kinocut-section-title text-xs font-medium opacity-75', style: { margin: 0, lineHeight: 1.15, fontFamily: 'var(--kc-display)', fontSize: '12px', fontWeight: 700, textTransform: 'uppercase', letterSpacing: '0.06em' }, children: text })
  const done = renders.recent.filter(r => r.kind === 'render')
  const lookups = renders.recent.filter(r => r.kind === 'activity')

  return jsxs('div', {
    className: 'kinocut-pane flex h-full flex-col gap-3 overflow-auto text-sm',
    tabIndex: -1,
    onKeyDown: onBayKey,
    'data-kc-theme': filmTheme.theme,
    'data-kc-mode': resolvedMode,
    'data-kc-density': filmTheme.density,
    'data-kc-solid': String(filmTheme.solid),
    children: [
      jsx('div', {
        className: 'kinocut-bezel',
        children: jsxs('header', {
          className: 'kinocut-bezel-core kinocut-header-core flex flex-col gap-2',
          children: [
            jsxs('div', {
              className: 'flex flex-wrap items-center justify-between gap-2',
              children: [
                jsxs('div', {
                  className: 'flex items-center gap-2',
                  children: [
                    jsx(LabCrest, { theme: filmTheme.theme, size: 22 }),
                    jsxs('div', {
                      className: 'flex flex-col',
                      children: [
                        jsxs('div', {
                          className: 'flex items-center gap-1.5',
                          children: [
                            jsx('span', { className: 'kinocut-bath-code', 'aria-hidden': 'true', children: activeMeta.code }),
                            jsxs('h2', { className: 'flex items-center gap-1.5 tracking-tight', style: { margin: 0, fontFamily: 'var(--kc-display)', fontSize: '14px', fontWeight: 700 }, children: [jsx(KinocutWordmark, { height: 12 }), jsx('span', { className: 'text-xs kinocut-muted', style: { fontWeight: 500 }, children: 'Studio' })] })
                          ]
                        }),
                        jsx('span', { className: 'text-xs opacity-70', children: activeMeta.formula })
                      ]
                    })
                  ]
                }),
                jsx('div', {
                  className: 'kinocut-theme-bar',
                  role: 'group',
                  'aria-label': 'Color polarity',
                  children: POLARITY_PRESETS.map(p => themeBtn(p.label, filmTheme.polarity === p.id, () => setFilmTheme({ polarity: p.id }), `pol-${p.id}`))
                })
              ]
            }),
            jsxs('div', {
              className: 'kinocut-controls-stack',
              children: [
                jsx('div', { className: 'kinocut-theme-bar', role: 'group', 'aria-label': 'Film chemistry bath system', children: FILM_THEMES.map(t => themeBtn(t.label, filmTheme.theme === t.id, () => setFilmTheme({ theme: t.id }), t.id)) }),
                jsx('div', { className: 'kinocut-theme-bar', role: 'group', 'aria-label': 'Emulsion density and readability', children: [...DENSITY_PRESETS.map(d => themeBtn(d.label, filmTheme.density === d.id, () => setFilmTheme({ density: d.id }), d.id)), themeBtn('Solid', filmTheme.solid, () => setFilmTheme({ solid: !filmTheme.solid }), 'solid')] })
              ]
            })
          ]
        })
      }),
      active.length === 0 && done.length === 0 && lookups.length === 0 &&
        row('empty-state', [jsx('p', { className: 'opacity-75', children: 'Start a Kinocut edit in chat to see its progress here.' }, 'p')], 0, false),
      ...active.map(a => {
        const eta = effectiveRemainingMs(a, now)
        return row(a.key || a.tool_id, [
          jsxs('div', {
            className: 'flex items-center justify-between gap-2 font-semibold',
            children: [
              jsxs('span', {
                className: 'flex items-center gap-1.5',
                children: [
                  jsx('span', { className: 'kinocut-live-led', 'data-live': String(!a.stale), 'data-stale': String(Boolean(a.stale)), 'aria-hidden': 'true' }),
                  jsxs('span', {
                    children: [
                      a.stale ? `${humanizeToolName(a.tool)} has no recent updates` : `${humanizeToolName(a.tool)} is running`,
                      a.percent === null || a.stale ? '.' : jsxs('span', { style: { fontVariantNumeric: 'tabular-nums' }, children: [` · ${a.percent}%`, eta === null ? '' : `, about ${formatDuration(eta)} left`] })
                    ]
                  })
                ]
              }, 't'),
              a.stale ? jsx('button', { type: 'button', className: 'kinocut-action', onClick: () => store.dismiss(a.key), children: 'Dismiss' }, 'd') : null
            ]
          }, 'h'),
          jsx(ProgressBar, { tool: a.tool, percent: a.stale ? null : a.percent }, 'p'),
          a.message ? jsx('div', { className: 'break-words opacity-75', children: a.message }, 'm') : null
        ], 0, !a.stale)
      }),
      done.length > 0 && jsxs('section', { className: 'kinocut-section flex flex-col gap-2', children: [heading('Renders'), ...RecentList({ items: done, row, ctx, saveFile })] }, 'sec-renders'),
      lookups.length > 0 && jsxs('section', { className: 'kinocut-section flex flex-col gap-2', children: [heading('Activity'), ...RecentList({ items: lookups, row, ctx, saveFile })] }, 'sec-activity')
    ]
  })
}

function StatusItem({ store, onOpen, filmThemeStore }) {
  const { renders, flash } = useStore(store)
  const filmTheme = useFilmThemeState(filmThemeStore)
  const active = Object.values(renders.active)
  const hasLiveRun = active.some(a => !a.stale)
  const activeMeta = FILM_THEMES.find(t => t.id === filmTheme.theme) || FILM_THEMES[1]
  let label = `Kinocut · ${activeMeta.label.replace(/^\d+\s+/, '')}`
  let title = `Open Kinocut Studio (${activeMeta.label})`
  if (active.length > 0) {
    const a = active[active.length - 1]
    const aName = humanizeToolName(a.tool)
    label = a.stale
      ? `Kinocut · ${aName} (stale)`
      : `Kinocut · ${aName}${a.percent === null ? '' : ` ${a.percent}%`}`
    if (a.message) title = a.message
  } else if (flash) {
    const symbol = flash.failed ? '✗' : flash.status === 'done' ? '✓' : '•'
    label = `Kinocut ${symbol} ${humanizeToolName(flash.tool)}`
  } else {
    const renderCount = renders.recent.filter(r => r.kind === 'render').length
    if (renderCount > 0) label = `Kinocut · ${activeMeta.label.replace(/^\d+\s+/, '')} · ${renderCount} ready`
  }
  return jsxs('button', {
    type: 'button',
    className: 'kinocut-statusbar-chip',
    'data-kc-theme': filmTheme.theme,
    'data-live': hasLiveRun ? 'true' : 'false',
    title,
    onClick: onOpen,
    children: [
      jsx(LabCrest, { theme: filmTheme.theme, size: 12 }),
      hasLiveRun
        ? jsx('span', { className: 'kinocut-live-led', 'data-live': 'true', 'aria-hidden': 'true' })
        : null,
      jsx('span', { children: label })
    ]
  })
}

export default {
  id: 'kinocut',
  name: 'Kinocut',
  defaultEnabled: false,
  register(ctx) {
    ensureKinocutStyles()
    const store = createStore(ctx)
    const filmThemeStore = createFilmThemeStore(ctx)
    const saveFile = captureGatewayFileDownload ? captureGatewayFileDownload() : null
    const renderPane = () => jsx(RendersPane, { store, ctx, saveFile, filmThemeStore })

    const openPane = () => {
      if (typeof host.openWorkspace === 'function') {
        host.openWorkspace(PANE_ID, {
          title: 'Kinocut Studio',
          surface: 'tool-panel',
          minWidth: '22rem',
          render: renderPane
        })
      } else if (typeof host.notify === 'function') {
        host.notify({ kind: 'info', message: 'Open the "Kinocut Studio" pane from the layout.' })
      }
    }

    for (const [type, kind] of [
      ['tool.start', 'start'],
      ['tool.progress', 'progress'],
      ['tool.complete', 'complete']
    ]) {
      ctx.onEvent(type, frame => store.dispatch(kind, frame && frame.payload, eventScope(frame)))
    }

    const gatewayAtom = host.state && host.state.gateway
    if (gatewayAtom && (typeof gatewayAtom.listen === 'function' || typeof gatewayAtom.subscribe === 'function')) {
      let prevGw = typeof gatewayAtom.get === 'function' ? gatewayAtom.get() : null
      const onGw = nextGw => {
        if (nextGw === prevGw) return
        const wasOpen = prevGw === 'open' || prevGw === 'connected'
        prevGw = nextGw
        if (nextGw && nextGw !== 'open' && nextGw !== 'connecting' && (wasOpen || nextGw === 'closed' || nextGw === 'disconnected' || nextGw === 'error')) {
          store.dispatch('disconnect', {}, '')
        }
      }
      const unsubGw = typeof gatewayAtom.listen === 'function'
        ? gatewayAtom.listen(onGw)
        : gatewayAtom.subscribe(onGw)
      if (typeof unsubGw === 'function') ctx.onDispose(unsubGw)
    }

    const contributions = [
      {
        id: 'status',
        area: STATUSBAR_AREAS.right,
        order: 125,
        render: () => jsx(StatusItem, { store, onOpen: openPane, filmThemeStore })
      },
      {
        id: 'show',
        area: PALETTE_AREA,
        data: {
          id: 'kinocut.show-renders',
          label: 'Kinocut: Show Kinocut Studio',
          keywords: ['kinocut', 'studio', 'render', 'video', 'progress', 'review'],
          run: openPane
        }
      }
    ]

    if (TOOL_MEDIA_RENDERER_AREA) {
      contributions.push({
        id: 'tool-media',
        area: TOOL_MEDIA_RENDERER_AREA,
        data: {
          tools: ['mcp__kinocut__*'],
          render: props =>
            jsx(KinocutToolMediaCard, {
              ...props,
              ctx,
              captureDownload: captureGatewayFileDownload ? captureGatewayFileDownload() : saveFile,
              onOpenStudio: openPane,
              filmThemeStore
            })
        }
      })
    }

    // Only register the legacy right pane on older desktops without `host.openWorkspace`,
    // avoiding Portal's right-panel Close-button collision (`!isTool`).
    if (typeof host.openWorkspace !== 'function') {
      contributions.push({
        id: 'pane',
        area: 'panes',
        title: 'Kinocut Studio',
        data: { placement: 'right', width: '300px' },
        render: renderPane
      })
    }

    ctx.registerMany(contributions)
  }
}
