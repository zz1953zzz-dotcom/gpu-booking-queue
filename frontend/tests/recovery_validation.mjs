import assert from 'node:assert/strict'
import { acceptOriginalApplication, queryOriginalApplication, retryOriginalApplication, readApplicationCache } from '../src/api.js'

const saved = new Map()
globalThis.window = { dispatchEvent() {} }
globalThis.localStorage = {
  get length() { return saved.size }, key(index) { return [...saved.keys()][index] },
  getItem(key) { return saved.get(key) ?? null }, setItem(key, value) { saved.set(key, value) },
  removeItem(key) { saved.delete(key) },
}
const data = { request_id: '326e9823-d244-4d13-a204-5262ec3b5375', device_id: 1,
  start_mode: 'now', min_memory_gb: '16', duration_minutes: '30' }
const key = `gpu:immediate-application:1:${data.request_id}`
const start_at = '2026-12-31T05:06:00+00:00'
const end_at = '2026-12-31T05:36:00+00:00'
const original = { request_id: data.request_id, sequence: 7, start_mode: 'now', status: 'PROCESSING',
  original_payload: data, received_at: start_at, start_at, end_at,
  recovery_started_at: null, recovery_deadline: null, result: null }
const confirmation = { request_id: data.request_id, sequence: 7, code: 'USE_CONFIRMED', message: '已登记开始',
  usage: { id: 1, device_id: 1, server: 'server', gpu_identifier: 'GPU', status: 'IN_USE', start_at, end_at } }
const rejection = { request_id: data.request_id, sequence: 7, code: 'USE_REJECTED', message: '设备不存在',
  reason_code: 'DEVICE_NOT_FOUND', requested_period: { start_at, end_at }, conflicts: [] }
const pending = { request_id: data.request_id, sequence: 7, code: 'APPLICATION_PENDING', message: '处理中', start_at, end_at }
let reply
globalThis.fetch = async (path) => {
  if (path === '/api/auth/csrf/') return new Response(JSON.stringify({ csrf_token: 'a'.repeat(64) }), { status: 200 })
  if (path.endsWith('/retry/')) return new Response(JSON.stringify(reply), {
    status: reply.code === 'APPLICATION_PENDING' ? 202 : reply.code === 'USE_REJECTED' ? 409 : 200,
  })
  return new Response(JSON.stringify(original), { status: 200 })
}
const cases = []
for (const sample of [confirmation, rejection, pending]) {
  for (const corruption of ['sequence', 'start_at', 'end_at']) {
    reply = structuredClone(sample)
    if (corruption === 'sequence') reply.sequence++
    else {
      const period = reply.usage ?? reply.requested_period ?? reply
      // Preserve duration as well, so exact original bounds must reject it.
      period.start_at = corruption === 'start_at' ? '2026-12-31T06:06:00+00:00' : '2026-12-31T04:06:00+00:00'
      period.end_at = corruption === 'start_at' ? '2026-12-31T06:36:00+00:00' : '2026-12-31T04:36:00+00:00'
    }
    saved.set(key, JSON.stringify(data))
    await assert.rejects(retryOriginalApplication(1, data, undefined, false, original),
      (failure) => failure.code === 'APPLICATION_UNCONFIRMED')
    assert.equal(saved.get(key), JSON.stringify(data))
    cases.push({ code: sample.code, corruption, cached: true })
  }
}
reply = confirmation
saved.set(key, JSON.stringify(data))
const result = await retryOriginalApplication(1, data)
assert.equal(saved.has(key), true, 'returning a terminal is not current-epoch acceptance')
acceptOriginalApplication(1, data, result)
assert.equal(saved.has(key), false)
const damaged = 'gpu:immediate-application:1:00000000-0000-4000-8000-000000000000'
saved.set(damaged, '{broken')
saved.set(key, JSON.stringify(data))
const cache = readApplicationCache(1)
assert.equal(cache.entries.length, 1)
assert.match(cache.warning, /已损坏/)
assert.equal(saved.get(damaged), '{broken')
console.log(JSON.stringify({ cases, acceptedCleanup: true, damagedEntryPreserved: true, validIndependentEntries: cache.entries.length }))
