import { request, timestampMicroseconds, faultDescription } from './api.js'

const id = (v) => Number.isSafeInteger(v) && v > 0
const uuid = (v) => typeof v === 'string' && /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(v)
const prefix = (account) => `gpu:coordination-write:${account}:`
const stamp = (v) => typeof v === 'string' && /(?:Z|[+-]\d\d:\d\d)$/.test(v) && Number.isFinite(Date.parse(v))
export function positiveDecimal(value) {
  if (typeof value !== 'string' || !/^\+?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?![\s\S])/.test(value)) return null
  const [whole = '', fraction = ''] = value.replace(/^\+/, '').split('.')
  const normalized = `${whole.replace(/^0+/, '') || '0'}.${fraction.replace(/0+$/, '')}`
  return /[1-9]/.test(normalized) ? normalized : null
}
const reservation = (r) => id(r?.reservation_id) && id(r.user_id) && id(r.expected_version) && id(r.device_id)
  && stamp(r.start_at) && stamp(r.end_at) && Date.parse(r.start_at) < Date.parse(r.end_at)
  && (r.minimum_memory_gb === null || positiveDecimal(r.minimum_memory_gb) !== null)
const wait = (w) => id(w?.wait_id) && id(w.user_id) && id(w.device_id)
  && ['WAITING', 'AFFECTED', 'READY', 'PROCESSING', 'CLAIMED', 'CLOSED', 'CANCELLED'].includes(w.status)
  && (w.duration_minutes === null || Number.isSafeInteger(w.duration_minutes) && w.duration_minutes > 0)
const errors = new Map([
  ...['INVALID_INPUT'].map((code) => [code, 400]),
  ...['AUTH_REQUIRED', 'SESSION_EXPIRED'].map((code) => [code, 401]),
  ...['FORBIDDEN', 'CSRF_FAILED'].map((code) => [code, 403]),
  ...['PLAN_NOT_FOUND', 'REQUEST_NOT_FOUND'].map((code) => [code, 404]),
  ...['SESSION_CHANGED', 'REQUEST_ID_ALREADY_USED', 'STALE_VERSION', 'STALE_DECISION', 'STALE_COORDINATOR', 'STALE_QUEUE', 'STALE_RESERVATION', 'CONFIRMATIONS_REQUIRED', 'COORDINATOR_REQUIRED', 'ADMIN_RECUSAL_REQUIRED', 'SELF_PRIORITY_FORBIDDEN', 'ARRANGEMENT_CONFLICT', 'PLAN_ALREADY_APPLIED', 'EXECUTION_TIMEOUT', 'RESERVATION_NOT_EDITABLE', 'INVALID_CHANGE_WINDOW', 'INVALID_CHANGE_DURATION', 'INSUFFICIENT_MEMORY'].map((code) => [code, 409]),
])
export function coordinationFailure(message = '协调结果尚未确认，请按原编号核对。') {
  return Object.assign(new Error(message), { code: 'RESPONSE_UNREADABLE' })
}
export function coordinationPlan(p) {
  const v = p?.current_version
  return id(p?.id) && ['RESERVATION', 'WAIT_ORDER'].includes(p.kind)
    && ['PENDING', 'DISPUTED', 'READY', 'STALE', 'APPLIED'].includes(p.status)
    && id(p.coordinator_id) && Number.isSafeInteger(p.coordinator_revision)
    && id(v?.id) && id(v.number) && typeof v.reason === 'string'
    && Array.isArray(v.before) && Array.isArray(v.after) && Array.isArray(v.affected_user_ids)
    && v.affected_user_ids.every(id) && Array.isArray(v.decisions)
    && [...v.before, ...v.after].every(p.kind === 'RESERVATION' ? reservation : wait)
    && v.decisions.every((d) => id(d.user_id) && ['AGREE', 'DISAGREE', 'PENDING'].includes(d.decision)
      && Number.isSafeInteger(d.revision) && d.revision >= 0)
}
function entryValid(entry, account) {
  return entry?.account_id === account && typeof entry.path === 'string'
    && /^(?:plans(?:\/[1-9][0-9]*\/(?:versions|transfer|execute))?|confirmations\/[1-9][0-9]*\/decision)$/.test(entry.path)
    && uuid(entry.data?.request_id)
}
export function coordinationPending(account) {
  const entries = []
  try {
    for (let i = 0; i < localStorage.length; i++) {
      const key = localStorage.key(i)
      if (!key?.startsWith(prefix(account))) continue
      const value = JSON.parse(localStorage.getItem(key))
      if (!entryValid(value, account) || key !== prefix(account) + value.data.request_id) throw Error()
      entries.push(value)
    }
  } catch { throw coordinationFailure('无法读取协调原请求记录，请先恢复浏览器存储后核对，暂不能提交新操作。') }
  return entries
}
export function rememberCoordination(entry) {
  try {
    if (!entryValid(entry, entry.account_id)) throw Error()
    const key = prefix(entry.account_id) + entry.data.request_id, value = JSON.stringify(entry)
    localStorage.setItem(key, value)
    if (localStorage.getItem(key) !== value) throw Error()
  } catch { throw coordinationFailure('无法保存原请求编号，本次未提交。请恢复浏览器存储后重试。') }
}
export function forgetCoordination(entry) {
  try { localStorage.removeItem(prefix(entry.account_id) + entry.data.request_id) }
  catch { throw coordinationFailure('结果已收到，但原请求记录尚未清除，请继续核对原编号。') }
}
const operationFor = (path) => path === 'plans' ? 'create' : path.endsWith('/versions') ? 'version' : path.split('/').at(-1)
function sameValue(a, b) {
  if (a === b) return true
  if (!a || !b || typeof a !== 'object' || typeof b !== 'object' || Array.isArray(a) !== Array.isArray(b)) return false
  const keys = Object.keys(a)
  return keys.length === Object.keys(b).length && keys.every((key) => Object.hasOwn(b, key) && sameValue(a[key], b[key]))
}
function validateAction(reply, path, data, accountId, status) {
  if (reply?.request_id !== data.request_id || typeof reply.message !== 'string') throw coordinationFailure()
  if (status !== 202 && !stamp(reply.decided_at)) throw coordinationFailure()
  const target = path.match(/^(?:plans|confirmations)\/([1-9][0-9]*)\//)?.[1]
  if (status >= 400) {
    if (errors.get(reply.code) !== status || reply.plan && (!coordinationPlan(reply.plan) || target && reply.plan.id !== Number(target))) throw coordinationFailure()
    if (reply.code === 'ARRANGEMENT_CONFLICT' && (!Array.isArray(reply.conflicts) || !reply.conflicts.length || !reply.conflicts.every((c) => id(c.reservation_id)
      && typeof c.code === 'string' && typeof c.source?.type === 'string' && (c.source.id === null || id(c.source.id)) && id(c.source.device_id)
      && stamp(c.overlap?.start_at) && stamp(c.overlap?.end_at) && timestampMicroseconds(c.overlap.start_at) < timestampMicroseconds(c.overlap.end_at)))) throw coordinationFailure()
    return
  }
  const expected = { create: 'PLAN_SAVED', version: 'VERSION_SAVED', decision: 'DECISION_SAVED', transfer: 'COORDINATOR_TRANSFERRED', execute: 'ARRANGEMENT_APPLIED' }[operationFor(path)]
  if (status === 202) {
    if (operationFor(path) !== 'execute' || reply.code !== 'PROCESSING') throw coordinationFailure()
    return
  }
  if (status !== (['create', 'version'].includes(operationFor(path)) ? 201 : 200)
    || reply.code !== expected || !coordinationPlan(reply.plan) || target && reply.plan.id !== Number(target)) throw coordinationFailure()
  const p = reply.plan
  if (['create', 'version'].includes(operationFor(path))) {
    const v = p.current_version
    if (v.reason !== faultDescription(data.reason) || p.kind !== data.kind) throw coordinationFailure()
    if (data.kind === 'WAIT_ORDER') {
      if (!sameValue(v.after.map((row) => row.wait_id), data.wait_ids) || v.after.some((row) => row.device_id !== data.device_id)
        || v.queue_token !== data.queue_token) throw coordinationFailure()
    } else if (v.after.length !== data.adjustments.length || v.after.some((row, i) => {
      const sent = data.adjustments[i]
      return row.reservation_id !== sent.reservation_id || row.expected_version !== sent.expected_version || row.device_id !== sent.device_id
        || timestampMicroseconds(row.start_at) !== timestampMicroseconds(sent.start_at) || timestampMicroseconds(row.end_at) !== timestampMicroseconds(sent.end_at)
        || sent.minimum_memory_gb != null && positiveDecimal(row.minimum_memory_gb) !== positiveDecimal(sent.minimum_memory_gb)
    })) throw coordinationFailure()
  }
  if (path === 'plans' && (p.kind !== data.kind || p.current_version.number !== 1)) throw coordinationFailure()
  if (path.endsWith('/versions') && (p.kind !== data.kind || p.current_version.number !== data.expected_version + 1)) throw coordinationFailure()
  if (path.endsWith('/execute') && (p.status !== 'APPLIED' || p.current_version.number !== data.expected_version || p.coordinator_revision !== data.expected_coordinator_revision)) throw coordinationFailure()
  if (path.endsWith('/transfer') && (p.current_version.number !== data.expected_version || p.coordinator_id !== data.coordinator_id || p.coordinator_revision !== data.expected_coordinator_revision + 1)) throw coordinationFailure()
  if (path.endsWith('/decision')) {
    const d = p.current_version.decisions.find((row) => row.user_id === accountId)
    if (p.current_version.number !== data.expected_version || d?.revision !== data.expected_decision_revision + 1 || d.decision !== data.decision) throw coordinationFailure()
  }
}
export function coordinationReceipt(receipt, entry) {
  const target = entry.path.match(/^(?:plans|confirmations)\/([1-9][0-9]*)\//)?.[1]
  if (!entryValid(entry, entry.account_id) || receipt?.request_id !== entry.data.request_id
    || receipt.operation !== operationFor(entry.path) || !sameValue(receipt.original_payload, entry.data)
    || target && receipt.plan_id !== Number(target)) throw coordinationFailure()
  validateAction(receipt.result, entry.path, entry.data, entry.account_id, receipt.http_status)
  if (entry.path === 'plans' && receipt.http_status === 201 && receipt.plan_id !== receipt.result.plan.id) throw coordinationFailure()
  return receipt.result
}
export async function coordinationRequest(path, { accountId, deviceSession, data, signal } = {}) {
  const headers = { 'X-Application-Account': String(accountId) }
  if (deviceSession) headers['X-Device-Session'] = deviceSession
  if (data) {
    const csrf = await request('auth/csrf', { signal, expectedStatus: 200 })
    signal?.throwIfAborted()
    if (typeof csrf?.csrf_token !== 'string' || !/^[A-Za-z0-9]{64}$/.test(csrf.csrf_token)) throw coordinationFailure()
    headers['X-CSRFToken'] = csrf.csrf_token
    headers['Content-Type'] = 'application/json'
  }
  let reply
  try {
    reply = await request(`coordination/${path}`, { headers, signal, method: data ? 'POST' : 'GET',
      expectedStatus: data ? (body) => body?.code === 'PROCESSING' ? 202 : ['PLAN_SAVED', 'VERSION_SAVED'].includes(body?.code) ? 201 : 200 : 200,
      ...(data ? { body: JSON.stringify(data) } : {}) })
  } catch (failure) {
    if (!failure.status || failure.status >= 500) throw failure
    if (errors.get(failure.code) !== failure.status || typeof failure.payload?.message !== 'string'
      || (failure.payload.request_id !== undefined && failure.payload.request_id !== data?.request_id)) throw coordinationFailure()
    if (data && (failure.payload.request_id !== undefined || failure.code === 'ARRANGEMENT_CONFLICT')) validateAction(failure.payload, path, data, accountId, failure.status)
    throw failure
  }
  if (data) {
    validateAction(reply, path, data, accountId, reply.code === 'PROCESSING' ? 202 : ['PLAN_SAVED', 'VERSION_SAVED'].includes(reply.code) ? 201 : 200)
  } else if (path === 'plans' || path === 'confirmations') {
    if (!Array.isArray(reply?.plans) || !reply.plans.every(coordinationPlan)) throw coordinationFailure()
    if (path === 'confirmations' && reply.plans.some((p) => p.current_version.affected_user_ids.some((u) => u !== accountId)
      || [...p.current_version.before, ...p.current_version.after, ...p.current_version.decisions].some((r) => r.user_id !== accountId))) throw coordinationFailure()
  } else if (path === 'options') {
    if (!Array.isArray(reply?.devices) || !reply.devices.every((d) => id(d?.id) && typeof d.server === 'string' && typeof d.gpu_identifier === 'string')
      || !Array.isArray(reply.reservations) || !reply.reservations.every(reservation)
      || !Array.isArray(reply.administrators) || !reply.administrators.every((a) => id(a?.id) && typeof a.username === 'string')
      || !Array.isArray(reply.queues) || !reply.queues.every((q) => id(q?.device_id) && typeof q.queue_token === 'string'
        && Array.isArray(q.waits) && q.waits.every(wait))) throw coordinationFailure()
  } else if (path.startsWith('requests/')) {
    if (reply?.request_id !== path.slice(9) || !Number.isInteger(reply.http_status)
      || typeof reply.result?.code !== 'string' || typeof reply.result?.message !== 'string') throw coordinationFailure()
  } else if (path !== 'options' && !coordinationPlan(reply)) throw coordinationFailure()
  return reply
}
