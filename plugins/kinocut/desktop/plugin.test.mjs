// node --test plugins/kinocut/desktop/plugin.test.mjs
// plugin.js imports the Hermes SDK (unresolvable here), so load only the marked pure reducer block.
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { test } from 'node:test'

const src = readFileSync(new URL('./plugin.js', import.meta.url), 'utf8')
const begin = src.indexOf('// --- reducer:begin')
const end = src.indexOf('// --- reducer:end')
assert.ok(begin >= 0 && end > begin, 'reducer markers present')
const block = src.slice(begin, end)
const {
  reduceRenders,
  initialRenders,
  runKind,
  LOOKUP_TOOLS,
  eventScope,
  isFailedComplete,
  formatDuration,
  effectiveRemainingMs,
  unwrapOperationName,
  extractQcMeta,
  serializeRenders,
  hydrateRenders
} = await import(
  'data:text/javascript;base64,' + Buffer.from(block).toString('base64')
)

const T = 'mcp__kinocut__video_trim'
const OK = { result: { success: true } }
const ev = (type, payload, now = 0) => ({ type, payload, now })

test('start -> progress -> complete', () => {
  let s = reduceRenders(initialRenders(), ev('start', { tool_id: 'a', name: T }, 1000))
  assert.equal(s.active.a.tool, 'video_trim')
  assert.equal(s.active.a.percent, null)
  s = reduceRenders(s, ev('progress', { tool_id: 'a', name: T, percent: 42, message: 'encoding' }, 1500))
  assert.equal(s.active.a.percent, 42)
  assert.equal(s.active.a.message, 'encoding')
  s = reduceRenders(s, ev('complete', { tool_id: 'a', name: T, ...OK }, 3500))
  assert.deepEqual(s.active, {})
  assert.equal(s.recent.length, 1)
  assert.equal(s.recent[0].status, 'done')
  assert.equal(s.recent[0].durationMs, 2500)
  assert.equal(s.recent[0].message, 'encoding')
})

test('failure is detected', () => {
  for (const extra of [{ error: 'boom' }, { ok: false }, { is_error: true }, { result: { error: 'x' } }]) {
    let s = reduceRenders(initialRenders(), ev('start', { tool_id: 'f', name: T }))
    s = reduceRenders(s, ev('complete', { tool_id: 'f', name: T, ...extra }))
    assert.equal(s.recent[0].status, 'failed')
  }
})

test('running estimates use advancing progress samples', () => {
  const progress = (percent, now) => ev('progress', { tool_id: 'eta', name: T, percent }, now)
  let s = reduceRenders(initialRenders(), progress(20, 1000))
  assert.equal(s.active.eta.remainingMs, null)
  s = reduceRenders(s, progress(50, 2500))
  assert.equal(s.active.eta.remainingMs, 2500)
  s = reduceRenders(s, progress(100, 5000))
  assert.equal(s.active.eta.remainingMs, null)
})

test('finished renders retain the output size reported by Kinocut', () => {
  const result = JSON.stringify({ result: JSON.stringify({ success: true, size_bytes: 1048576 }) })
  const s = reduceRenders(initialRenders(), ev('complete', { tool_id: 'size', name: T, result }))
  assert.equal(s.recent[0].sizeBytes, 1048576)
})

test('message-only progress retains the last valid percentage and ETA', () => {
  const payload = { tool_id: 'progress', name: T }
  let state = reduceRenders(initialRenders(), ev('progress', { ...payload, percent: 10 }, 0))
  state = reduceRenders(state, ev('progress', { ...payload, percent: 40 }, 1000))
  for (const percent of [undefined, ' ', false, []]) {
    state = reduceRenders(state, ev('progress', { ...payload, percent, message: 'encoding' }, 2000))
    assert.equal(state.active.progress.percent, 40)
    assert.equal(state.active.progress.remainingMs, 2000)
  }
})

test('nested gateway failure retains its cause and never reports an output size', () => {
  const result = JSON.stringify({ is_error: true, content: [{ text: 'render stopped' }], size_bytes: 16 })
  const state = reduceRenders(initialRenders(), ev('complete', { tool_id: 'constructor', name: T, result }))
  const [row] = state.recent
  assert.equal(row.historyId, 1)
  assert.equal(row.status, 'failed')
  assert.equal(row.message, 'render stopped')
  assert.equal(row.sizeBytes, null)
})

test('non-Kinocut tools are ignored', () => {
  const s0 = initialRenders()
  assert.equal(reduceRenders(s0, ev('start', { tool_id: 'x', name: 'mcp__other__render' })), s0)
  assert.equal(reduceRenders(s0, ev('start', { tool_id: 'x', name: 'terminal' })), s0)
  assert.equal(reduceRenders(s0, ev('start', { tool_id: 'x' })), s0)
})

test('kinocut matching: kinocut MCP server (any case), or a bare video_/audio_/kinocut tool', () => {
  for (const name of ['mcp__KinoCut__anything', 'mcp__kinocut-dev__video_info', 'video_info', 'audio_ops', 'kinocut_do']) {
    const s = reduceRenders(initialRenders(), ev('start', { tool_id: 'k', name }))
    assert.ok(s.active.k, name)
  }
})

test('recent is capped at 10, newest first', () => {
  let s = initialRenders()
  for (let i = 0; i < 15; i++) {
    s = reduceRenders(s, ev('start', { tool_id: `t${i}`, name: T }, i))
    s = reduceRenders(s, ev('complete', { tool_id: `t${i}`, name: T }, i + 1))
  }
  assert.equal(s.recent.length, 10)
  assert.equal(s.recent[0].tool_id, 't14')
  assert.equal(s.recent[9].tool_id, 't5')
})

test('percent is clamped to 0-100', () => {
  let s = reduceRenders(initialRenders(), ev('progress', { tool_id: 'p', name: T, percent: 250 }))
  assert.equal(s.active.p.percent, 100)
  s = reduceRenders(initialRenders(), ev('progress', { tool_id: 'p', name: T, percent: -5 }))
  assert.equal(s.active.p.percent, 0)
  s = reduceRenders(s, ev('progress', { tool_id: 'p', name: T, percent: null }))
  assert.equal(s.active.p.percent, 0, 'null keeps the last known percent')
})

test('reducer does not mutate its input', () => {
  const s0 = reduceRenders(initialRenders(), ev('start', { tool_id: 'm', name: T }))
  const snap = JSON.stringify(s0)
  reduceRenders(s0, ev('complete', { tool_id: 'm', name: T }))
  assert.equal(JSON.stringify(s0), snap)
})

test('another MCP server with video_ tools is ignored', () => {
  const s = reduceRenders(initialRenders(), { type: 'start', payload: { tool_id: 'x', name: 'mcp__othervideo__video_trim' } })
  assert.equal(Object.keys(s.active).length, 0)
})

test('kinocut error objects show their message', () => {
  let s = reduceRenders(initialRenders(), { type: 'start', payload: { tool_id: 'e', name: 'mcp__kinocut__video_trim' } })
  s = reduceRenders(s, { type: 'complete', payload: { tool_id: 'e', name: 'mcp__kinocut__video_trim', result: { success: false, error: { message: 'bad range' } } } })
  assert.equal(s.recent[0].status, 'failed')
  assert.equal(s.recent[0].message, 'bad range')
})

test('lookups are tagged activity, everything else render', () => {
  assert.equal(runKind('video_info'), 'activity')
  assert.equal(runKind('search_tools'), 'activity')
  assert.equal(runKind('video_trim'), 'render')
  let s = reduceRenders(initialRenders(), ev('start', { tool_id: 'l', name: 'mcp__kinocut__video_info' }))
  s = reduceRenders(s, ev('complete', { tool_id: 'l', name: 'mcp__kinocut__video_info' }))
  s = reduceRenders(s, ev('start', { tool_id: 'r', name: T }))
  s = reduceRenders(s, ev('complete', { tool_id: 'r', name: T }))
  assert.deepEqual(s.recent.map(r => [r.tool, r.kind]), [['video_trim', 'render'], ['video_info', 'activity']])
})

test('a burst of lookups never pushes renders out of recent', () => {
  let s = reduceRenders(initialRenders(), ev('start', { tool_id: 'r', name: T }))
  s = reduceRenders(s, ev('complete', { tool_id: 'r', name: T }))
  for (let i = 0; i < 25; i++) {
    s = reduceRenders(s, ev('start', { tool_id: `l${i}`, name: 'mcp__kinocut__video_info' }))
    s = reduceRenders(s, ev('complete', { tool_id: `l${i}`, name: 'mcp__kinocut__video_info' }))
  }
  assert.equal(s.recent.filter(r => r.kind === 'activity').length, 10)
  assert.deepEqual(s.recent.filter(r => r.kind === 'render').map(r => r.tool_id), ['r'])
  assert.equal(LOOKUP_TOOLS.size, 11)
  assert.equal(runKind('video_direct'), 'activity', 'a plan writes no media')
  assert.equal(runKind('video_conversation'), 'activity', 'a conversation turn journals, it renders no media')
  assert.equal(runKind('video_conversation_capabilities'), 'activity', 'a capability report writes nothing')
})

test('the same tool_id in two sessions stays two rows', () => {
  const a = eventScope({ profile: 'p', connectionId: 'c1', session_id: 's1' })
  const b = eventScope({ profile: 'p', connectionId: 'c1', session_id: 's2' })
  assert.notEqual(a, b)
  let s = reduceRenders(initialRenders(), { type: 'start', payload: { tool_id: 'call_1', name: T }, scope: a })
  s = reduceRenders(s, { type: 'start', payload: { tool_id: 'call_1', name: T }, scope: b })
  assert.equal(Object.keys(s.active).length, 2)
  s = reduceRenders(s, { type: 'complete', payload: { tool_id: 'call_1', name: T }, scope: a })
  assert.equal(Object.keys(s.active).length, 1, 'completing one session leaves the other running')
  assert.equal(Object.values(s.active)[0].key, `${b}#call_1`)
})

test('progress that arrives after complete does not bring the run back', () => {
  let s = reduceRenders(initialRenders(), ev('start', { tool_id: 'z', name: T }))
  s = reduceRenders(s, ev('complete', { tool_id: 'z', name: T }))
  const after = reduceRenders(s, ev('progress', { tool_id: 'z', name: T, percent: 80 }))
  assert.equal(after, s)
  assert.deepEqual(after.active, {})
})

test('a reused tool_id starts a fresh run after the earlier run completed', () => {
  let s = reduceRenders(initialRenders(), ev('start', { tool_id: 'reuse', name: T }, 100))
  s = reduceRenders(s, ev('complete', { tool_id: 'reuse', name: T }, 200))
  s = reduceRenders(s, ev('start', { tool_id: 'reuse', name: T }, 300))

  assert.equal(s.active.reuse.startedAt, 300)
  assert.equal(s.recent.length, 1)
  assert.equal(s.recent[0].durationMs, 100)
})

test('completing a reused tool_id preserves each started run in history', () => {
  let s = initialRenders()
  s = reduceRenders(s, ev('start', { tool_id: 'reuse', name: T }, 100))
  s = reduceRenders(s, ev('complete', { tool_id: 'reuse', name: T, summary: 'first', ...OK }, 200))
  s = reduceRenders(s, ev('start', { tool_id: 'reuse', name: T }, 300))
  s = reduceRenders(s, ev('complete', { tool_id: 'reuse', name: T, error: 'second failed' }, 400))

  assert.equal(s.recent.length, 2)
  assert.deepEqual(s.recent.map(r => [r.status, r.message]), [['failed', 'second failed'], ['done', 'first']])
})

test('a duplicate complete for a finished run is not recorded twice', () => {
  let s = reduceRenders(initialRenders(), ev('start', { tool_id: 'dup', name: T }, 100))
  s = reduceRenders(s, ev('complete', { tool_id: 'dup', name: T, summary: 'once' }, 200))
  const after = reduceRenders(s, ev('complete', { tool_id: 'dup', name: T, summary: 'again' }, 300))
  assert.equal(after, s)
  assert.equal(after.recent.length, 1)
})

test('a Hermes text-wrapped failure counts as failed', () => {
  const inner = JSON.stringify({ success: false, error: 'Output path already exists' })
  for (const result of [inner, JSON.stringify({ result: inner }), { result: inner }]) {
    assert.equal(isFailedComplete({ result }), true, JSON.stringify(result))
    let s = reduceRenders(initialRenders(), ev('start', { tool_id: 'w', name: T }))
    s = reduceRenders(s, ev('complete', { tool_id: 'w', name: T, result }))
    assert.equal(s.recent[0].status, 'failed')
    assert.equal(s.recent[0].message, 'Output path already exists')
  }
  assert.equal(isFailedComplete({ result: JSON.stringify({ success: true, output: 'x.mp4' }) }), false)
  assert.equal(isFailedComplete({ result: 'plain text, not JSON' }), false)
})

test('an MCP isError result counts as failed', () => {
  assert.equal(isFailedComplete({ result: { isError: true, content: [{ type: 'text', text: 'nope' }] } }), true)
})

test('outer failure flag survives unwrapping the inner cause', () => {
  for (const cause of ['Missing source', { message: 'Missing source' }, JSON.stringify({ error: 'Missing source' })]) {
    const result = JSON.stringify({ is_error: true, result: cause })
    const [row] = reduceRenders(initialRenders(), ev('complete', { tool_id: 'f', name: T, result })).recent
    assert.equal(row.status, 'failed')
    assert.equal(row.message, 'Missing source')
  }
})

test('regressive progress cannot undo 100% or revive an ETA', () => {
  let state = initialRenders()
  for (const [percent, now] of [[20, 0], [100, 1000], [95, 1500]]) {
    state = reduceRenders(state, ev('progress', { tool_id: 'p', name: T, percent }, now))
  }
  assert.equal(state.active.p.percent, 100)
  assert.equal(state.active.p.remainingMs, null)
})

test('ETA measures resumed progress from the end of a stall', () => {
  let state = initialRenders()
  for (const [percent, now] of [[10, 0], [40, 1000], [40, 61000], [60, 62000]]) {
    state = reduceRenders(state, ev('progress', { tool_id: 'p', name: T, percent }, now))
  }
  assert.equal(state.active.p.remainingMs, 2000)
})

test('ETA drops silent stall gaps and recovers on resumed forward progress', () => {
  let state = initialRenders()
  for (const [percent, now] of [[10, 0], [40, 1000], [60, 62000]]) {
    state = reduceRenders(state, ev('progress', { tool_id: 'p', name: T, percent }, now))
  }
  assert.equal(state.active.p.remainingMs, null)
  state = reduceRenders(state, ev('progress', { tool_id: 'p', name: T, percent: 80 }, 63000))
  assert.equal(state.active.p.remainingMs, 1000)
})

test('repeated percentages without a stall still accumulate enough progress for an ETA', () => {
  let state = initialRenders()
  const samples = [[10, 0], [10, 500], [20, 1000], [20, 1500], [30, 2000], [30, 2500], [40, 3000]]
  for (const [percent, now] of samples) {
    state = reduceRenders(state, ev('progress', { tool_id: 'p', name: T, percent }, now))
  }
  assert.equal(state.active.p.percent, 40)
  assert.equal(state.active.p.remainingMs, 7000)
})

test('MiB values that overflow in bytes have no display size', () => {
  const result = { size_mb: Number.MAX_VALUE }
  const [row] = reduceRenders(initialRenders(), ev('complete', { tool_id: 's', name: T, result })).recent
  assert.equal(row.sizeBytes, null)
})

test('queued durable job is never labeled done and retains job_id (D7-001/C5-001)', () => {
  const queued = {
    success: true,
    operation: 'repurpose',
    job_id: 'job:123',
    status: 'queued',
    clips: []
  }
  let s = reduceRenders(initialRenders(), ev('start', { tool_id: 'q1', name: 'mcp__kinocut__video_repurpose' }, 100))
  s = reduceRenders(s, ev('complete', { tool_id: 'q1', name: 'mcp__kinocut__video_repurpose', result: JSON.stringify(queued) }, 250))
  assert.equal(s.recent.length, 1)
  assert.equal(s.recent[0].status, 'queued')
  assert.notEqual(s.recent[0].status, 'done')
  assert.equal(s.recent[0].jobId, 'job:123')
})

test('submitted and running durable job statuses stay distinct from done', () => {
  for (const [wireStatus, expected] of [['submitted', 'submitted'], ['pending', 'queued'], ['running', 'running'], ['in_progress', 'running']]) {
    const result = { success: true, job_id: `job:${wireStatus}`, status: wireStatus }
    let s = reduceRenders(initialRenders(), ev('start', { tool_id: wireStatus, name: T }, 10))
    s = reduceRenders(s, ev('complete', { tool_id: wireStatus, name: T, result }, 20))
    assert.equal(s.recent[0].status, expected)
    assert.equal(s.recent[0].jobId, `job:${wireStatus}`)
  }
})

test('ambiguous completion envelopes never default to done (D7-004)', () => {
  for (const payload of [
    { tool_id: 'u1', name: T },
    { tool_id: 'u2', name: T, result: null },
    { tool_id: 'u3', name: T, result: 'plain text, not JSON' },
    { tool_id: 'u4', name: T, result: {} }
  ]) {
    let s = reduceRenders(initialRenders(), ev('start', { tool_id: payload.tool_id, name: T }, 100))
    s = reduceRenders(s, ev('complete', payload, 200))
    assert.equal(s.recent[0].status, 'unknown', JSON.stringify(payload))
    assert.notEqual(s.recent[0].status, 'done')
  }
})

test('structuredContent failure without outer error flag counts as failed (D7-004)', () => {
  const payload = {
    tool_id: 'sc1',
    name: T,
    result: { structuredContent: { success: false, error: 'codec unsupported' } }
  }
  assert.equal(isFailedComplete(payload), true)
  const [row] = reduceRenders(initialRenders(), ev('complete', payload, 500)).recent
  assert.equal(row.status, 'failed')
  assert.equal(row.message, 'codec unsupported')
})

test('terminal summary takes precedence over stale progress message on done (D7-004)', () => {
  let s = reduceRenders(initialRenders(), ev('start', { tool_id: 'sum', name: T }, 100))
  s = reduceRenders(s, ev('progress', { tool_id: 'sum', name: T, percent: 50, message: 'encoding frame 50' }, 200))
  s = reduceRenders(s, ev('complete', { tool_id: 'sum', name: T, summary: 'Trimmed 12.0s clip', ...OK }, 500))
  assert.equal(s.recent[0].status, 'done')
  assert.equal(s.recent[0].message, 'Trimmed 12.0s clip')
})

test('completed rows retain output artifact paths, review card, directive, and sha256 (D7-009)', () => {
  const result = JSON.stringify({
    success: true,
    output_path: '/renders/cut.mp4',
    size_bytes: 2048,
    preview_directive: '::preview{file="/renders/cut_review_card.html"}',
    plays_inline: true,
    review_card: {
      created: true,
      output_path: '/renders/cut_review_card.html',
      input_sha256: 'a'.repeat(64)
    }
  })
  let s = reduceRenders(initialRenders(), ev('start', { tool_id: 'art', name: T }, 100))
  s = reduceRenders(s, ev('complete', { tool_id: 'art', name: T, result }, 600))
  const [row] = s.recent
  assert.equal(row.status, 'done')
  assert.equal(row.outputPath, '/renders/cut.mp4')
  assert.equal(row.reviewCardPath, '/renders/cut_review_card.html')
  assert.equal(row.previewDirective, '::preview{file="/renders/cut_review_card.html"}')
  assert.equal(row.playsInline, true)
  assert.equal(row.artifactSha256, 'a'.repeat(64))
})

test('active map is capped and never leaks 500/500 uncapped rows on missing completes (D7-003/C5-002)', () => {
  let s = initialRenders()
  for (let i = 0; i < 500; i++) {
    s = reduceRenders(s, ev('start', { tool_id: `run_${i}`, name: T }, i * 10))
  }
  assert.ok(Object.keys(s.active).length <= 50, `active leaked: ${Object.keys(s.active).length}`)
  assert.ok(s.recent.length > 0, 'evicted rows should surface in recent as stale')
  assert.equal(s.recent[0].status, 'stale')
})

test('nameless complete handles known tool_id and marks unmatched active runs stale + dismissible (D7-003/C5-002)', () => {
  let s = reduceRenders(initialRenders(), ev('start', { tool_id: 'k1', name: T }, 100))
  s = reduceRenders(s, ev('complete', { tool_id: 'k1', result: { success: true, output_path: '/tmp/a.mp4' } }, 200))
  assert.deepEqual(s.active, {})
  assert.equal(s.recent[0].status, 'done')
  assert.equal(s.recent[0].outputPath, '/tmp/a.mp4')

  s = reduceRenders(initialRenders(), ev('start', { tool_id: 'k2', name: T }, 100))
  s = reduceRenders(s, ev('complete', {}, 300))
  assert.equal(s.active.k2.stale, true)
  assert.equal(s.active.k2.status, 'stale')
  assert.equal(s.active.k2.remainingMs, null)

  s = reduceRenders(s, { type: 'dismiss', key: 'k2', now: 400 })
  assert.deepEqual(s.active, {})
})

test('tick and disconnect mark idle/disconnected active entries stale without marking failed (D7-003)', () => {
  let s = reduceRenders(initialRenders(), ev('start', { tool_id: 'idle1', name: T }, 0))
  s = reduceRenders(s, { type: 'tick', now: 10 * 60 * 1000 })
  assert.equal(s.active.idle1.stale, true)
  assert.equal(s.active.idle1.status, 'stale')

  let s2 = reduceRenders(initialRenders(), { type: 'start', payload: { tool_id: 'dc1', name: T }, scope: 's1', now: 0 })
  s2 = reduceRenders(s2, { type: 'disconnect', scope: 's1', now: 5000 })
  assert.equal(s2.active['s1#dc1'].stale, true)
  assert.equal(s2.active['s1#dc1'].status, 'stale')
})

test('ETA expires across unreported stalls and message-only updates (D7-007)', () => {
  const payload = { tool_id: 'stall', name: T }
  let s = reduceRenders(initialRenders(), ev('progress', { ...payload, percent: 10 }, 0))
  s = reduceRenders(s, ev('progress', { ...payload, percent: 40 }, 1000))
  assert.equal(s.active.stall.remainingMs, 2000)
  // At 61s, a message-only progress update must drop the frozen ETA.
  s = reduceRenders(s, ev('progress', { ...payload, message: 'still working' }, 61_000))
  assert.equal(s.active.stall.percent, 40)
  assert.equal(s.active.stall.remainingMs, null)

  // Even without a progress event, effectiveRemainingMs expires in silence.
  let s2 = reduceRenders(initialRenders(), ev('progress', { ...payload, percent: 10 }, 0))
  s2 = reduceRenders(s2, ev('progress', { ...payload, percent: 40 }, 1000))
  assert.equal(effectiveRemainingMs(s2.active.stall, 2000), 2000)
  assert.equal(effectiveRemainingMs(s2.active.stall, 61_000), null)

  // Start-less completion without duration_s records null duration instead of 0 ms.
  const [row] = reduceRenders(initialRenders(), ev('complete', { tool_id: 'nodur', name: T, ...OK }, 5000)).recent
  assert.equal(row.durationMs, null)
})

test('formatDuration never renders 1 m 60 s or 60.0 s at rollover boundaries (D7-026)', () => {
  assert.equal(formatDuration(0), '0 ms')
  assert.equal(formatDuration(999.6), '1.0 s')
  assert.equal(formatDuration(59_940), '59.9 s')
  assert.equal(formatDuration(59_950), '1 m 0 s')
  assert.equal(formatDuration(60_000), '1 m 0 s')
  assert.equal(formatDuration(119_400), '1 m 59 s')
  assert.equal(formatDuration(119_600), '2 m 0 s')
  assert.equal(formatDuration(null), '')
  assert.equal(formatDuration(-5), '')
})

test('family dispatchers unwrap args.operation so read-only lookups go to Activity', () => {
  let s = initialRenders()
  s = reduceRenders(
    s,
    ev('start', {
      tool_id: 'qc1',
      name: 'mcp__kinocut__video_qc_ops',
      args: { operation: 'video_job_status', params: { project_dir: '/p', job_id: 'job:1' } }
    }, 100)
  )
  assert.equal(s.active.qc1.tool, 'video_job_status')
  s = reduceRenders(s, ev('complete', { tool_id: 'qc1', name: 'mcp__kinocut__video_qc_ops', ...OK }, 200))
  assert.equal(s.recent[0].tool, 'video_job_status')
  assert.equal(s.recent[0].kind, 'activity')

  s = reduceRenders(
    s,
    ev('start', {
      tool_id: 'pl1',
      name: 'mcp__kinocut__video_plan_ops',
      args: { operation: 'video_direct', params: { input_path: '/a.mp4' } }
    }, 300)
  )
  s = reduceRenders(s, ev('complete', { tool_id: 'pl1', name: 'mcp__kinocut__video_plan_ops', ...OK }, 400))
  assert.equal(s.recent[0].tool, 'video_direct')
  assert.equal(s.recent[0].kind, 'activity')

  s = reduceRenders(
    s,
    ev('start', {
      tool_id: 'ed1',
      name: 'mcp__kinocut__video_edit_ops',
      args: { operation: 'video_trim', params: { input_path: '/a.mp4' } }
    }, 500)
  )
  s = reduceRenders(s, ev('complete', { tool_id: 'ed1', name: 'mcp__kinocut__video_edit_ops', ...OK }, 600))
  assert.equal(s.recent[0].tool, 'video_trim')
  assert.equal(s.recent[0].kind, 'render')
})

test('extractQcMeta and clips normalization retain probe, QC, and absolute paths', () => {
  const payload = {
    success: true,
    project_dir: '/proj/repurpose',
    output_path: '/proj/repurpose/tiktok.mp4',
    media_line: 'MEDIA:/proj/repurpose/tiktok.mp4',
    artifact_sha256: 'b'.repeat(64),
    audio_lufs: -14.2,
    caption_qa: { passed: true },
    qc_verdict: 'pass',
    review: {
      duration: 62.5,
      resolution: '1080x1920',
      fps: 30,
      codec: 'h264',
      size_bytes: 4_200_000,
      sha256: 'b'.repeat(64)
    },
    clips: [
      { platform: 'tiktok', output: '.kinocut/repurpose/tiktok.mp4', receipt_ref: '.kinocut/jobs/1/receipt.json' }
    ]
  }
  const meta = extractQcMeta(JSON.stringify(payload))
  assert.equal(meta.duration, 62.5)
  assert.equal(meta.resolution, '1080x1920')
  assert.equal(meta.fps, 30)
  assert.equal(meta.codec, 'h264')
  assert.equal(meta.sizeBytes, 4_200_000)
  assert.equal(meta.audioLufs, -14.2)
  assert.equal(meta.captionQa, 'pass')
  assert.equal(meta.qcVerdict, 'pass')
  assert.equal(meta.sha256, 'b'.repeat(64))

  let s = reduceRenders(initialRenders(), ev('start', { tool_id: 'c1', name: 'mcp__kinocut__video_repurpose' }, 10))
  s = reduceRenders(s, ev('complete', { tool_id: 'c1', name: 'mcp__kinocut__video_repurpose', result: payload }, 20))
  assert.equal(s.recent[0].projectDir, '/proj/repurpose')
  assert.equal(s.recent[0].clips[0].outputPath, '/proj/repurpose/.kinocut/repurpose/tiktok.mp4')
  assert.equal(s.recent[0].clips[0].receiptPath, '/proj/repurpose/.kinocut/jobs/1/receipt.json')
})

test('serializeRenders and hydrateRenders persist bounded recent history cleanly', () => {
  let s = initialRenders()
  s = reduceRenders(s, ev('start', { tool_id: 'p1', name: T }, 100))
  s = reduceRenders(s, ev('complete', { tool_id: 'p1', name: T, result: { success: true, output_path: '/out/p1.mp4' } }, 200))
  const saved = serializeRenders(s)
  const restored = hydrateRenders(saved)
  assert.deepEqual(restored.active, {})
  assert.equal(restored.recent.length, 1)
  assert.equal(restored.recent[0].outputPath, '/out/p1.mp4')
  assert.ok(restored.nextHistoryId > 1)
})

// --- Full plugin.js + fake Hermes SDK contract tests -----------------------
import { register as registerModuleLoader } from 'node:module'

const FAKE_SDK_SPEC = 'data:text/javascript;base64,' + Buffer.from(`
  export const TOOL_MEDIA_RENDERER_AREA = 'transcript.toolMedia';
  export const STATUSBAR_AREAS = { left: 'statusBar.left', right: 'statusBar.right' };
  export const PALETTE_AREA = 'commandPalette';
  // A live view of the installed host, so a test that installs its own host is seen whichever test imported the plugin first.
  export const host = new Proxy({}, {
    get: (_, key) => globalThis.__FAKE_HERMES_HOST__?.[key],
    has: (_, key) => Object.hasOwn(globalThis.__FAKE_HERMES_HOST__ || {}, key)
  });
  export function captureGatewayFileDownload() {
    return (path, name) => globalThis.__FAKE_HERMES_CALLS__.downloads.push({ path, name });
  }
  export function writeClipboardText(text) {
    globalThis.__FAKE_HERMES_CALLS__.clipboard.push(text);
    return Promise.resolve(true);
  }
`).toString('base64')

const FAKE_REACT_SPEC = 'data:text/javascript;base64,' + Buffer.from(`
  export function useState(init) {
    const rt = globalThis.__FAKE_REACT_RT__;
    return rt.useState(init);
  }
  export function useEffect(fn, deps) {
    const rt = globalThis.__FAKE_REACT_RT__;
    return rt.useEffect(fn, deps);
  }
`).toString('base64')

const FAKE_JSX_SPEC = 'data:text/javascript;base64,' + Buffer.from(`
  export function jsx(type, props, key) {
    return { $$typeof: 'fake-el', type, props: props || {}, key: key ?? null };
  }
  export const jsxs = jsx;
`).toString('base64')

const LOADER_HOOK = 'data:text/javascript;base64,' + Buffer.from(`
  const MAP = {
    '@hermes/plugin-sdk': ${JSON.stringify(FAKE_SDK_SPEC)},
    'react': ${JSON.stringify(FAKE_REACT_SPEC)},
    'react/jsx-runtime': ${JSON.stringify(FAKE_JSX_SPEC)}
  };
  export async function resolve(specifier, context, nextResolve) {
    if (Object.hasOwn(MAP, specifier)) {
      return { shortCircuit: true, url: MAP[specifier] };
    }
    return nextResolve(specifier, context);
  }
`).toString('base64')

registerModuleLoader(LOADER_HOOK, import.meta.url)

function createReactRuntime() {
  let states = []
  let idx = 0
  let prevEffects = []
  let pendingEffects = []
  let cleanups = []
  return {
    useState(init) {
      const i = idx++
      if (!(i in states)) states[i] = typeof init === 'function' ? init() : init
      const setState = next => {
        states[i] = typeof next === 'function' ? next(states[i]) : next
      }
      return [states[i], setState]
    },
    useEffect(fn, deps) {
      const effIdx = pendingEffects.length
      pendingEffects.push({ idx: effIdx, fn, deps })
    },
    render(elFn) {
      globalThis.__FAKE_REACT_RT__ = this
      idx = 0
      pendingEffects = []
      const tree = elFn()
      const effects = pendingEffects
      pendingEffects = []
      for (const eff of effects) {
        const prev = prevEffects[eff.idx]
        const changed =
          !prev ||
          !eff.deps ||
          !prev.deps ||
          eff.deps.length !== prev.deps.length ||
          eff.deps.some((d, j) => !Object.is(d, prev.deps[j]))
        if (changed) {
          if (typeof prev?.cleanup === 'function') prev.cleanup()
          const cleanup = eff.fn()
          if (typeof cleanup === 'function') cleanups.push(cleanup)
          prevEffects[eff.idx] = { deps: eff.deps, cleanup }
        }
      }
      return tree
    },
    cleanup() {
      for (const fn of cleanups) fn()
      cleanups = []
    }
  }
}

function collectElements(node, out = []) {
  if (!node || typeof node !== 'object') return out
  if (Array.isArray(node)) {
    for (const child of node) collectElements(child, out)
    return out
  }
  if (node.$$typeof === 'fake-el') {
    if (typeof node.type === 'function') {
      collectElements(node.type(node.props), out)
    } else {
      out.push(node)
      collectElements(node.props?.children, out)
    }
  }
  return out
}

function textOf(node) {
  if (typeof node === 'string' || typeof node === 'number') return String(node)
  if (!node || typeof node !== 'object') return ''
  if (Array.isArray(node)) return node.map(textOf).join('')
  if (typeof node.type === 'function') return textOf(node.type(node.props))
  return textOf(node.props?.children)
}

test('plugin.js full SDK integration: TOOL_MEDIA_RENDERER_AREA, tool-panel drawer, persistence, disconnect, actions', async () => {
  const calls = {
    openWorkspace: [],
    composerSubmit: [],
    composerInsert: [],
    composerFocus: [],
    revealPath: [],
    downloads: [],
    clipboard: [],
    petSay: [],
    notify: []
  }
  globalThis.__FAKE_HERMES_CALLS__ = calls

  let gwListeners = new Set()
  let gwState = 'open'
  globalThis.__FAKE_HERMES_HOST__ = {
    state: {
      gateway: {
        get: () => gwState,
        listen: fn => {
          gwListeners.add(fn)
          return () => gwListeners.delete(fn)
        }
      }
    },
    openWorkspace: (id, opts) => {
      calls.openWorkspace.push({ id, opts })
      return () => {}
    },
    notify: msg => calls.notify.push(msg),
    composer: {
      submit: (sid, text) => {
        calls.composerSubmit.push({ sid, text })
        return true
      },
      insertText: (sid, text, opts) => {
        calls.composerInsert.push({ sid, text, opts })
        return Promise.resolve(true)
      },
      focus: sid => calls.composerFocus.push(sid)
    }
  }

  const pluginMod = await import('./plugin.js')
  const plugin = pluginMod.default
  assert.equal(plugin.id, 'kinocut')
  assert.equal(plugin.defaultEnabled, false)

  const backingStorage = new Map()
  const makeCtx = () => {
    const events = new Map()
    const contribs = []
    const disposers = []
    return {
      events,
      contribs,
      disposers,
      ctx: {
        onEvent: (type, fn) => {
          if (!events.has(type)) events.set(type, [])
          events.get(type).push(fn)
          return () => {}
        },
        onDispose: fn => disposers.push(fn),
        setTimeout: () => () => {},
        setInterval: () => () => {},
        registerMany: list => {
          contribs.push(...list)
          return () => {}
        },
        os: {
          revealPath: p => {
            calls.revealPath.push(p)
            return Promise.resolve(true)
          }
        },
        pet: {
          say: (text, opts) => {
            calls.petSay.push({ text, opts })
            return () => {}
          }
        },
        storage: {
          get: (k, fb) => (backingStorage.has(k) ? backingStorage.get(k) : fb),
          set: (k, v) => backingStorage.set(k, v)
        }
      }
    }
  }

  const host1 = makeCtx()
  plugin.register(host1.ctx)

  // No raw right-pane contribution when host.openWorkspace exists (avoids Portal close-button collision).
  assert.equal(host1.contribs.some(c => c.area === 'panes'), false)
  const statusContrib = host1.contribs.find(c => c.area === 'statusBar.right')
  const paletteContrib = host1.contribs.find(c => c.area === 'commandPalette')
  const mediaContrib = host1.contribs.find(c => c.area === 'transcript.toolMedia')
  assert.ok(statusContrib && paletteContrib && mediaContrib)
  assert.deepEqual(mediaContrib.data.tools, ['mcp__kinocut__*'])

  // Palette opens Studio via surface: 'tool-panel'.
  paletteContrib.data.run()
  assert.equal(calls.openWorkspace.length, 1)
  assert.equal(calls.openWorkspace[0].id, 'kinocut-renders')
  assert.equal(calls.openWorkspace[0].opts.surface, 'tool-panel')

  // Statusbar chip stays quietly visible even when idle.
  const rtStatus = createReactRuntime()
  const statusEl = statusContrib.render()
  const statusTree = rtStatus.render(() => statusEl.type(statusEl.props))
  assert.equal(textOf(statusTree), 'Kinocut · Edit Bay')
  rtStatus.cleanup()

  // TOOL_MEDIA_RENDERER_AREA returns fallback for non-video.
  const fallbackSentinel = { $$typeof: 'fake-el', type: 'div', props: { children: 'fallback' } }
  const rtAudio = createReactRuntime()
  const nonVideoEl = mediaContrib.data.render({
    file: { kind: 'audio', path: '/a.mp3', name: 'a.mp3', mime: 'audio/mp3', resolveUrl: async () => 'u' },
    toolName: 'mcp__kinocut__video_extract_audio',
    fallback: fallbackSentinel
  })
  const nonVideoRendered = rtAudio.render(() => nonVideoEl.type(nonVideoEl.props))
  assert.equal(nonVideoRendered, fallbackSentinel)
  rtAudio.cleanup()

  // TOOL_MEDIA_RENDERER_AREA renders streamed <video controls playsInline>, QC strip, safe-zone toggle, and composer actions.
  const longPath = '/renders/' + 'very_long_segment_'.repeat(15) + 'cut_final_take.mp4'
  assert.ok(longPath.length > 260)
  const rtMedia = createReactRuntime()
  const mediaProps = {
    file: {
      kind: 'video',
      path: longPath,
      name: 'cut_final_take.mp4',
      mime: 'video/mp4',
      resolveUrl: async () => 'https://gateway.local/api/media/stream?id=1'
    },
    toolName: 'mcp__kinocut__video_trim',
    toolCallId: 'tc_1',
    args: {},
    result: JSON.stringify({
      success: true,
      output_path: longPath,
      audio_lufs: -14.2,
      caption_qa: { passed: true },
      qc_verdict: 'pass',
      review: {
        duration: 185.0,
        resolution: '1080x1920',
        fps: 30,
        codec: 'h264',
        size_bytes: 5_242_880,
        sha256: 'c'.repeat(64)
      }
    }),
    sessionId: 'sess_42',
    fallback: fallbackSentinel
  }
  const renderMedia = () => {
    const el = mediaContrib.data.render(mediaProps)
    return el.type(el.props)
  }
  rtMedia.render(renderMedia)
  await new Promise(r => setTimeout(r, 0))
  let mediaTree = rtMedia.render(renderMedia)
  let els = collectElements(mediaTree)
  const videoEl = els.find(e => e.type === 'video')
  assert.ok(videoEl, 'video element rendered')
  assert.equal(videoEl.props.controls, undefined)
  assert.ok(els.some(e => e.type === 'button' && textOf(e) === 'Play'), 'custom optical dock Play button rendered')
  assert.equal(videoEl.props.playsInline, true)
  assert.equal(videoEl.props.src, 'https://gateway.local/api/media/stream?id=1')
  const cardText = textOf(mediaTree)
  assert.ok(cardText.includes('1080\u00d71920'))
  assert.ok(cardText.includes('30 fps'))
  assert.ok(cardText.includes('H.264'))
  assert.ok(cardText.includes('\u221214.2 LUFS'))
  assert.ok(cardText.includes('Captions: pass'))
  assert.ok(cardText.includes('QC: pass'))
  assert.ok(cardText.includes('Verified'))
  assert.ok(els.some(e => e.type === 'span' && e.props.title === 'c'.repeat(64) && textOf(e) === 'Verified'))

  // Safe-zone toggle adds CSS SVG overlay.
  const isSafeZoneSvg = e => e.type === 'svg' && e.props.viewBox === '0 0 100 100'
  assert.equal(els.some(isSafeZoneSvg), false)
  const btn916 = els.find(e => e.type === 'button' && textOf(e) === '9:16')
  btn916.props.onClick()
  mediaTree = rtMedia.render(renderMedia)
  els = collectElements(mediaTree)
  assert.ok(els.some(isSafeZoneSvg), '9:16 safe-zone SVG rendered')

  // Approve & export submits full untruncated path (>260 chars) + explicit family verbs via host.composer.submit.
  const approveBtn = els.find(e => e.type === 'button' && textOf(e) === 'Approve & export')
  approveBtn.props.onClick()
  await new Promise(r => setTimeout(r, 0))
  assert.equal(calls.composerSubmit.length, 1)
  assert.equal(calls.composerSubmit[0].sid, 'sess_42')
  assert.ok(calls.composerSubmit[0].text.includes(longPath))
  assert.ok(calls.composerSubmit[0].text.includes('video_qc_ops'))
  assert.ok(calls.composerSubmit[0].text.includes('video_edit_ops'))
  assert.ok(calls.composerSubmit[0].text.length > 500, 'no 500-char cliff on host.composer.submit')

  // Re-cut inserts into composer and focuses session.
  els.find(e => e.type === 'button' && textOf(e) === 'Re-cut').props.onClick()
  await new Promise(r => setTimeout(r, 0))
  assert.equal(calls.composerInsert.length, 1)
  assert.equal(calls.composerInsert[0].sid, 'sess_42')
  assert.deepEqual(calls.composerFocus, ['sess_42'])
  rtMedia.cleanup()

  // Emit tool events and check Drawer actions, dead-field rendering, pet.say, disconnect, and storage hydration.
  const emit = (type, payload) => {
    for (const fn of host1.ctx.events?.get?.(type) || host1.events.get(type) || []) {
      fn({ type, payload })
    }
  }
  emit('tool.start', { tool_id: 'r1', name: 'mcp__kinocut__video_trim' })
  // Gateway disconnect marks active run stale.
  gwState = 'closed'
  for (const fn of gwListeners) fn('closed')
  gwState = 'open'

  emit('tool.start', { tool_id: 'r2', name: 'mcp__kinocut__video_repurpose' })
  emit('tool.complete', {
    tool_id: 'r2',
    name: 'mcp__kinocut__video_repurpose',
    result: {
      success: true,
      project_dir: '/proj/r',
      output_path: '/proj/r/final.mp4',
      artifact_sha256: 'd'.repeat(64),
      review_card: { created: true, output_path: '/proj/r/card.html', input_sha256: 'd'.repeat(64) },
      clips: [{ platform: 'tiktok', output: 'tiktok.mp4', output_path: '/proj/r/tiktok.mp4' }]
    }
  })
  assert.ok(calls.petSay.some(p => p.text.includes('Finished Repurpose pack')))

  const rtPane = createReactRuntime()
  const paneEl = calls.openWorkspace[0].opts.render()
  const paneTree = rtPane.render(() => paneEl.type(paneEl.props))
  const paneEls = collectElements(paneTree)
  const paneText = textOf(paneTree)
  assert.ok(paneText.includes('card.html'), 'reviewCardPath rendered')
  assert.ok(paneText.includes('Verified'), 'artifactSha256 Verified badge rendered')
  assert.ok(paneEls.some(e => e.type === 'span' && e.props.title === 'd'.repeat(64) && textOf(e) === 'Verified'), 'artifactSha256 digest preserved in title')
  assert.ok(paneText.includes('tiktok: tiktok.mp4'), 'clips[] rendered')
  assert.ok(paneText.includes('has no recent updates'), 'disconnected run marked stale')

  for (const b of paneEls.filter(e => e.type === 'button' && textOf(e) === 'Copy path')) b.props.onClick()
  for (const b of paneEls.filter(e => e.type === 'button' && textOf(e) === 'Reveal')) b.props.onClick()
  for (const b of paneEls.filter(e => e.type === 'button' && textOf(e) === 'Save copy')) b.props.onClick()
  assert.ok(calls.clipboard.includes('/proj/r/final.mp4'))
  assert.ok(calls.clipboard.includes('/proj/r/tiktok.mp4'))
  assert.ok(calls.revealPath.includes('/proj/r/final.mp4'))
  assert.ok(calls.downloads.some(d => d.path === '/proj/r/final.mp4' && d.name === 'final.mp4'))
  rtPane.cleanup()

  // Storage hydration: registering a second instance restores recent renders.
  const host2 = makeCtx()
  plugin.register(host2.ctx)
  const rtStatus2 = createReactRuntime()
  const status2El = host2.contribs.find(c => c.area === 'statusBar.right').render()
  const status2 = rtStatus2.render(() => status2El.type(status2El.props))
  assert.equal(textOf(status2), 'Kinocut · Edit Bay · 1 ready')
  rtStatus2.cleanup()

  // Legacy fallback: without host.openWorkspace, pane registers in 'panes'.
  delete globalThis.__FAKE_HERMES_HOST__.openWorkspace
  const hostLegacy = makeCtx()
  plugin.register(hostLegacy.ctx)
  assert.ok(hostLegacy.contribs.some(c => c.area === 'panes'))
})

test('9:16 safe-zone guide draws the caption band to 78 % and the caption check line at 92 %, in that order', async () => {
  // Self-sufficient: bind the fake host the SDK reads, so the pin also runs first under --test-name-pattern.
  globalThis.__FAKE_HERMES_CALLS__ = { downloads: [], clipboard: [] }
  globalThis.__FAKE_HERMES_HOST__ = {
    state: { gateway: { get: () => 'open', listen: () => () => {} } },
    openWorkspace: () => () => {},
    notify: () => {},
    composer: {}
  }
  const plugin = (await import('./plugin.js')).default
  const contribs = []
  plugin.register({
    onEvent: () => () => {},
    onDispose: () => {},
    setTimeout: () => () => {},
    setInterval: () => () => {},
    registerMany: list => {
      contribs.push(...list)
      return () => {}
    },
    os: {},
    pet: {},
    storage: undefined
  })
  const media = contribs.find(c => c.area === 'transcript.toolMedia')
  assert.ok(media, 'tool media contribution registered')

  const rt = createReactRuntime()
  const mediaProps = {
    file: { kind: 'video', path: '/proj/r/v.mp4', name: 'v.mp4', mime: 'video/mp4', resolveUrl: async () => 'blob:v' },
    toolName: 'mcp__kinocut__video_trim',
    args: {},
    result: '{}',
    sessionId: 'sess_1',
    fallback: null
  }
  const render = () => {
    const el = media.data.render(mediaProps)
    return el.type(el.props)
  }
  rt.render(render)
  await new Promise(resolve => setTimeout(resolve, 0))
  let els = collectElements(rt.render(render))
  assert.equal(els.some(e => e.type === 'svg' && e.props.viewBox === '0 0 100 100'), false, 'guide stays off until a ratio is chosen')
  els.find(e => e.type === 'button' && textOf(e) === '9:16').props.onClick()

  els = collectElements(rt.render(render))
  const band = els.find(e => e.type === 'rect' && e.props.x === 8 && e.props.y === 66 && e.props.width === 84 && e.props.height === 12)
  const checkLine = els.find(e => e.type === 'line')
  assert.ok(band, 'caption band drawn')
  assert.ok(checkLine, 'caption check line drawn')
  assert.equal(band.props.y + band.props.height, 78)
  assert.equal(checkLine.props.y1, 92)
  assert.equal(checkLine.props.y2, 92)
  assert.ok(band.props.y + band.props.height < checkLine.props.y1, 'band ends above the check line')
  // The check line is the bottom edge of the box the safe-area check enforces: 8 % to 92 % of the width.
  assert.equal(checkLine.props.x1, 8)
  assert.equal(checkLine.props.x2, 92)
  rt.cleanup()
})

test('B switches to the next bay (Calcite -> Edit Bay -> Safelight) inside the studio pane, and leaves typing, modifiers and Shift alone', async () => {
  // Self-sufficient: bind the fake host the SDK reads, so the pin also runs first under --test-name-pattern.
  globalThis.__FAKE_HERMES_CALLS__ = { downloads: [], clipboard: [] }
  let pane
  globalThis.__FAKE_HERMES_HOST__ = {
    state: { gateway: { get: () => 'open', listen: () => () => {} } },
    notify: () => {},
    composer: {},
    openWorkspace: (id, opts) => { pane = opts.render; return () => {} }
  }
  const plugin = (await import('./plugin.js')).default
  const contribs = []
  plugin.register({
    onEvent: () => () => {},
    onDispose: () => {},
    setTimeout: () => () => {},
    setInterval: () => () => {},
    registerMany: list => { contribs.push(...list); return () => {} },
    os: {},
    pet: {},
    storage: undefined
  })
  contribs.find(c => c.area === 'commandPalette').data.run()
  assert.ok(pane, 'studio pane registered')

  const rt = createReactRuntime()
  const render = () => { const el = pane(); return el.type(el.props) }
  const bayOf = tree => {
    const els = collectElements(tree)
    return els.filter(e => e.type === 'button' && e.props['aria-pressed'] === true && /^(01 Calcite|02 Edit Bay|03 Safelight)$/.test(textOf(e))).map(textOf).join(',')
  }
  const press = props => {
    const tree = rt.render(render)
    assert.equal(typeof tree.props.onKeyDown, 'function', 'the pane itself handles the key')
    assert.equal(tree.props.tabIndex, -1, 'the pane takes focus on click so keys start inside it')
    tree.props.onKeyDown({ target: { tagName: 'BODY' }, ...props })
  }

  assert.equal(bayOf(rt.render(render)), '02 Edit Bay', 'default bay')
  press({ key: 'b' })
  assert.equal(bayOf(rt.render(render)), '03 Safelight')
  press({ key: 'B' })
  assert.equal(bayOf(rt.render(render)), '01 Calcite')
  press({ key: 'b' })
  assert.equal(bayOf(rt.render(render)), '02 Edit Bay', 'cycles back to Edit Bay')

  press({ key: 'b', shiftKey: true })
  press({ key: 'b', ctrlKey: true })
  press({ key: 'b', metaKey: true })
  press({ key: 'b', altKey: true })
  press({ key: 'b', target: { tagName: 'INPUT' } })
  press({ key: 'b', target: { tagName: 'TEXTAREA' } })
  press({ key: 'c' })
  assert.equal(bayOf(rt.render(render)), '02 Edit Bay', 'Shift, shortcuts, typing fields and other keys do not switch bays')
  rt.cleanup()
})
