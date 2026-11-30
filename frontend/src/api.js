const FETCH_TIMEOUT_MS = 10_000
const DEVICE_WRITE_ERROR_STATUS = {
  INVALID_INPUT: 400,
  AUTH_REQUIRED: 401,
  SESSION_EXPIRED: 401,
  FORBIDDEN: 403,
  CSRF_FAILED: 403,
  DEVICE_NOT_FOUND: 404,
  METHOD_NOT_ALLOWED: 405,
  DEVICE_ALREADY_REGISTERED: 409,
  SESSION_CHANGED: 409,
}
const APPLICATION_ERROR_STATUS = {
  INVALID_INPUT: 400,
  AUTH_REQUIRED: 401,
  SESSION_EXPIRED: 401,
  FORBIDDEN: 403,
  CSRF_FAILED: 403,
  METHOD_NOT_ALLOWED: 405,
  SESSION_CHANGED: 409,
  REQUEST_ID_ALREADY_USED: 409,
  RESERVATION_REJECTED: 409,
  USE_REJECTED: 409,
}
const CANCELLATION_ERROR_STATUS = {
  INVALID_INPUT: 400,
  AUTH_REQUIRED: 401,
  SESSION_EXPIRED: 401,
  FORBIDDEN: 403,
  CSRF_FAILED: 403,
  RESERVATION_NOT_FOUND: 404,
  SESSION_CHANGED: 409,
  STALE_RESERVATION: 409,
  RESERVATION_ALREADY_STARTED: 409,
  RESERVATION_NOT_CANCELLABLE: 409,
  RESERVATION_EXPIRED: 409,
}
const START_ERROR_STATUS = {
  ...CANCELLATION_ERROR_STATUS,
  REQUEST_ID_ALREADY_USED: 409,
  RESERVATION_START_REJECTED: 409,
  RESERVATION_NOT_STARTABLE: 409,
  RESERVATION_CANCELLED: 409,
  START_BEFORE_WINDOW: 409,
  REGISTRATION_DEADLINE_PASSED: 409,
  START_PROCESSING_TIMEOUT: 409,
  HANDOFF_BLOCKED: 409,
}
const RESERVATION_CONFLICT_CODES = new Set([
  'RESERVATION_OVERLAP', 'HOLD_OVERLAP', 'USE_OVERLAP',
  'OWN_RESERVATION_OVERLAP', 'OWN_USE_OVERLAP', 'MAINTENANCE', 'FAULT',
])
const RESERVATION_REJECTION_CODES = new Set([
  'START_IN_PAST', 'DEVICE_NOT_FOUND', 'INSUFFICIENT_MEMORY', 'CONFIRMATION_WRITE_FAILED',
  'APPLICATION_PROCESSING_TIMEOUT', 'ACCOUNT_NOT_MEMBER',
])
const TERMINAL_RESERVATION_CHANGE_CODES = new Set([
  'RESERVATION_STARTED_PERIOD', 'RESERVATION_ALREADY_STARTED', 'RESERVATION_NOT_EDITABLE',
])
const HANDOFF_REJECTION_CODES = new Set([
  'USE_NOT_RELEASED', 'RELEASE_PENDING_VERIFICATION', 'HANDOFF_AFTER_RECEIPT',
  'MATCH_CLOCK_UNCERTAIN',
])
const USE_REJECTION_CODES = new Set([
  'DEVICE_NOT_FOUND', 'INSUFFICIENT_MEMORY', 'CONFIRMATION_WRITE_FAILED',
  'USE_PERIOD_ELAPSED',
  'APPLICATION_PROCESSING_TIMEOUT', 'ACCOUNT_NOT_MEMBER',
])

class ApiError extends Error {
  constructor(code, message, payload = null, status = null) {
    super(message)
    this.code = code
    this.payload = payload
    this.status = status
  }
}

function isNonemptyText(value) {
  return typeof value === 'string' && value.length > 0
}

function isDeviceText(value) {
  // Match Python's whitespace and line boundaries for saved device fields.
  return isNonemptyText(value) && [...value].length <= 100
    && /[^\p{White_Space}\u001c-\u001f]/u.test(value)
    && !/[\0\n\r\v\f\u001c-\u001e\u0085\u2028\u2029]/u.test(value)
}

function isDeviceRecord(device) {
  return !!device && Number.isSafeInteger(device.id) && device.id > 0
    && isDeviceText(device.server) && isDeviceText(device.gpu_identifier)
    && (device.model === null || isDeviceText(device.model))
    && (device.memory_gb === null || (Number.isInteger(device.memory_gb)
      && device.memory_gb >= 1 && device.memory_gb <= 2_147_483_647))
}

export function isDeviceList(payload) {
  return Array.isArray(payload?.servers) && payload.servers.every(isDeviceText)
    && Array.isArray(payload.devices) && payload.devices.every(isDeviceRecord)
    && new Set(payload.devices.map((device) => device.id)).size === payload.devices.length
}

const SEARCH_FIELDS = ['min_memory_gb', 'start_mode', 'start_at', 'duration_minutes']
const AVAILABILITY_LABELS = new Map([
  ['UNAVAILABLE', '设备不可用'],
  ['CONFLICT', '存在已登记冲突'],
  ['NEEDS_CONFIRMATION', '信息需确认'],
  ['NO_KNOWN_CONFLICT', '未发现已登记冲突'],
])
const REASON_STATUS = new Map([
  ...['MAINTENANCE', 'FAULT'].map((code) => [code, 'UNAVAILABLE']),
  ...['RESERVATION_OVERLAP', 'HOLD_OVERLAP', 'USE_OVERLAP'].map((code) => [code, 'CONFLICT']),
  ...['ESTIMATE_ELAPSED_UNRELEASED', 'CONFIRMED_END_UNRELEASED', 'ESTIMATE_MISSING',
    'ESTIMATE_STALE', 'ESTIMATE_AFTER_START', 'RELEASE_PENDING_VERIFICATION'].map((code) => [code, 'NEEDS_CONFIRMATION']),
])

function isTimestamp(value) {
  return typeof value === 'string' && /(?:Z|[+-]\d{2}:\d{2})$/.test(value)
    && Number.isFinite(Date.parse(value))
}

function isPositiveId(value) {
  return Number.isSafeInteger(value) && value > 0
}

function isPeriod(value, allowOpenEnd = false) {
  return isTimestamp(value?.start_at)
    && (isTimestamp(value.end_at) || (allowOpenEnd && value.end_at === null))
}

function isContact(value) {
  return value === null || (isPositiveId(value?.user_id) && isNonemptyText(value.name)
    && (value.value === null || isNonemptyText(value.value)))
}

function isRiskReason(reason) {
  const status = REASON_STATUS.get(reason?.code)
  if (!status || reason.status !== status || !isNonemptyText(reason.message)) return false
  if (reason.detail !== undefined && !isNonemptyText(reason.detail)) return false
  if (reason.person !== undefined && !(isPositiveId(reason.person?.id) && isNonemptyText(reason.person.name))) return false
  if (reason.contact !== undefined && !isContact(reason.contact)) return false
  if (reason.overlap !== undefined && !isPeriod(reason.overlap)) return false
  if (status === 'UNAVAILABLE') {
    return isContact(reason.contact)
      && isPeriod(reason.period, reason.code === 'FAULT') && isPeriod(reason.overlap)
  }
  if (!isPeriod(reason.period) || (status === 'CONFLICT' && !isPeriod(reason.overlap))) return false
  if (status === 'NEEDS_CONFIRMATION' || reason.code === 'USE_OVERLAP') {
    return !!reason.person && isContact(reason.contact)
      && (reason.estimated_end_at === null || isTimestamp(reason.estimated_end_at))
      && (reason.estimate_updated_at === null || isTimestamp(reason.estimate_updated_at))
  }
  return reason.contact === undefined
}

function isAvailability(availability) {
  if (!AVAILABILITY_LABELS.has(availability?.status) || availability.label !== AVAILABILITY_LABELS.get(availability.status)
    || !Number.isSafeInteger(availability.waiting_count) || availability.waiting_count < 0
    || (availability.handoff_window != null && (!isPeriod(availability.handoff_window)
      || timestampMicroseconds(availability.handoff_window.start_at) >= timestampMicroseconds(availability.handoff_window.end_at)))
    || !Array.isArray(availability.reasons) || !availability.reasons.every(isRiskReason)) return false
  const priorities = [...AVAILABILITY_LABELS.keys()]
  const ranks = availability.reasons.map((reason) => priorities.indexOf(reason.status))
  return availability.status === (availability.reasons[0]?.status ?? 'NO_KNOWN_CONFLICT')
    && ranks.every((rank, index) => index === 0 || rank >= ranks[index - 1])
}

function isSearchResult(payload) {
  const valid = ['queried_at', 'start_at', 'end_at'].every((field) => isTimestamp(payload?.[field]))
    && Array.isArray(payload.matches)
    && payload.matches.every((device) => isDeviceRecord(device) && device.memory_gb !== null
      && isAvailability(device.availability))
    && Array.isArray(payload.missing_memory)
    && payload.missing_memory.every((device) => isDeviceRecord(device) && device.memory_gb === null
      && device.availability === undefined)
    && Array.isArray(payload.notices)
    && payload.notices.every((notice) => isNonemptyText(notice?.code) && isNonemptyText(notice.message))
  if (!valid) return false
  const ids = [...payload.matches, ...payload.missing_memory].map((device) => device.id)
  return new Set(ids).size === ids.length
}

export function beijingStart(value) {
  return value ? `${value}+08:00` : ''
}

export async function searchDevices(filters) {
  const query = new URLSearchParams({
    min_memory_gb: filters.min_memory_gb,
    start_mode: filters.start_mode,
    duration_minutes: filters.duration_minutes,
  })
  if (filters.start_mode === 'scheduled' && filters.start_at) {
    query.set('start_at', beijingStart(filters.start_at))
  }
  const result = await request('devices/search', { query })
  if (!isSearchResult(result)) {
    throw new ApiError('RESPONSE_UNREADABLE', '查卡结果读取失败，请重试')
  }
  return result
}

const NOTIFICATION_KINDS = {
  PROXY_RELEASE: ['proxy_release', 'proxy_release'],
  FAULT: ['fault', 'fault'],
  USE_OVERDUE: ['use', 'release'],
  RESERVATION_BLOCKED: ['reservation', 'reservation'],
  ADMIN_BLOCKED: ['handoff', 'handoff_review'],
  ADMIN_OVERDUE: ['handoff', 'handoff_review'],
}

function isNotification(item, detail = false) {
  const mapping = NOTIFICATION_KINDS[item?.kind]
  if (!mapping || !isPositiveId(item.id) || !isNonemptyText(item.message)
    || !isTimestamp(item.created_at) || !isTimestamp(item.trigger_at)
    || !isPositiveId(item.device?.id) || !isDeviceText(item.device.server) || !isDeviceText(item.device.gpu_identifier)
    || !(item.reservation_id === null || isPositiveId(item.reservation_id))
    || item.record?.type !== mapping[0] || item.entry?.type !== mapping[1] || !isNonemptyText(item.entry.label)
    || !isContact(item.contact)) return false
  if (item.kind === 'PROXY_RELEASE') {
    return isPositiveId(item.proxy_release_id) && item.record.id === item.proxy_release_id && isPositiveId(item.usage_id)
      && item.reservation_id === null && (!detail || item.current_record?.type === 'proxy_release'
        && item.current_record.id === item.proxy_release_id && item.current_record.read_only === true
        && isProxyRelease(item.current_record.proxy_release) && item.current_record.proxy_release.id === item.proxy_release_id
        && item.current_record.proxy_release.usage_id === item.usage_id)
  }
  if (item.kind === 'FAULT') {
    const current = item.current_record
    return isPositiveId(item.issue_id) && item.record.id === item.issue_id && item.usage_id === null
      && item.reservation_id === null && (!detail || current?.type === 'fault' && current.read_only === true
        && current.id === item.issue_id && isFaultRecord(current.fault)
        && current.fault.id === item.issue_id && current.fault.device_id === item.device.id)
  }
  if (!isPositiveId(item.usage_id) || item.record.id !== (mapping[0] === 'reservation' ? item.reservation_id : item.usage_id)) return false
  const blocked = ['RESERVATION_BLOCKED', 'ADMIN_BLOCKED'].includes(item.kind)
  if (blocked !== (item.reservation_id !== null)) return false
  if (!detail) return true
  const current = item.current_record
  return current?.type === item.record.type && current.id === item.record.id
    && typeof current.read_only === 'boolean' && current.read_only === (mapping[0] === 'handoff')
    && isUseRecord(current.usage) && current.usage.id === item.usage_id && current.usage.device_id === item.device.id
    && (item.reservation_id === null ? current.reservation === null
      : isReservation(current.reservation) && current.reservation.id === item.reservation_id
        && current.reservation.device_id === item.device.id)
}

export async function listNotifications(accountId, signal) {
  const reply = await request('notifications', {
    headers: { 'X-Application-Account': String(accountId) }, signal, expectedStatus: 200,
  })
  if (!isTimestamp(reply.server_time) || !Array.isArray(reply.notifications)
    || !reply.notifications.every((item) => isNotification(item))
    || new Set(reply.notifications.map((item) => item.id)).size !== reply.notifications.length) {
    throw new ApiError('RESPONSE_UNREADABLE', '通知读取失败，请重试')
  }
  return reply
}

export async function getNotification(accountId, id, signal) {
  const reply = await request(`notifications/${id}`, {
    headers: { 'X-Application-Account': String(accountId) }, signal, expectedStatus: 200,
  })
  if (!isNotification(reply, true) || reply.id !== id) {
    throw new ApiError('RESPONSE_UNREADABLE', '通知记录读取失败，请重试')
  }
  return reply
}

export function searchFieldErrors(failure) {
  return readFieldErrors(failure, SEARCH_FIELDS)
}

function readFieldErrors(failure, fields) {
  if (!['INVALID_INPUT', 'RESERVATION_REJECTED', 'RESERVATION_CHANGE_REJECTED'].includes(failure.code)) return {}
  const errors = failure.payload?.field_errors
  return Object.fromEntries(fields
    .filter((field) => isNonemptyText(errors?.[field]))
    .map((field) => [field, errors[field]]))
}

export function applicationFieldErrors(failure) {
  return readFieldErrors(failure, ['min_memory_gb', 'duration_minutes', 'start_at'])
}

const RESERVATION_CHANGE_FIELDS = ['device_id', 'min_memory_gb', 'duration_minutes', 'start_at', 'request_id', 'version']

export function reservationChangeFieldErrors(failure) {
  return readFieldErrors(failure, RESERVATION_CHANGE_FIELDS)
}

export function isTerminalReservationChange(reason) {
  return TERMINAL_RESERVATION_CHANGE_CODES.has(reason)
}

export function handoffContact(failure) {
  if (failure.code === 'USE_REJECTED' && HANDOFF_REJECTION_CODES.has(failure.payload.reason_code)) {
    return failure.payload.contact ?? null
  }
}

function isApplicationResult(payload, requestId) {
  return payload?.request_id === requestId && isPositiveId(payload.sequence) && isNonemptyText(payload.message)
}

function isConfirmation(payload, data) {
  const scheduled = data.start_mode === 'scheduled'
  const record = scheduled ? payload?.reservation : payload?.usage
  const expectedCode = scheduled ? 'RESERVATION_CONFIRMED' : 'USE_CONFIRMED'
  if (payload?.code !== expectedCode || !isApplicationResult(payload, data.request_id)
    || !isPositiveId(record?.id) || record.device_id !== data.device_id
    || !isDeviceText(record.server) || !isDeviceText(record.gpu_identifier)) return false
  const bounds = periodBounds(record, data.duration_minutes)
  return !!bounds && (scheduled
    ? bounds.start === timestampMicroseconds(data.start_at)
    : record.status === 'IN_USE')
}

export function timestampMicroseconds(value) {
  if (!isTimestamp(value)) return null
  const fraction = value.match(/\.(\d{1,6})(?=Z|[+-]\d{2}:\d{2}$)/)?.[1] ?? ''
  return BigInt(Date.parse(value)) * 1000n + BigInt(fraction.padEnd(6, '0').slice(3))
}

function periodBounds(period, durationMinutes) {
  const start = timestampMicroseconds(period?.start_at)
  const end = timestampMicroseconds(period?.end_at)
  const duration = Number(durationMinutes)
  if (start === null || end === null || !Number.isSafeInteger(duration) || duration < 1
    || end - start !== BigInt(duration) * 60_000_000n) return null
  return { start, end }
}

function scheduledBounds(data) {
  const start = timestampMicroseconds(data.start_at)
  const duration = Number(data.duration_minutes)
  if (start === null || !Number.isSafeInteger(duration) || duration < 1) return null
  return { start, end: start + BigInt(duration) * 60_000_000n }
}

function conflictsWithin(conflicts, bounds) {
  return conflicts.every((conflict) => {
    if (!RESERVATION_CONFLICT_CODES.has(conflict?.code) || !isNonemptyText(conflict.message)) return false
    const start = timestampMicroseconds(conflict.overlap?.start_at)
    const end = timestampMicroseconds(conflict.overlap?.end_at)
    return start !== null && end !== null && bounds.start <= start && start < end && end <= bounds.end
  })
}

function isReservation(record) {
  return isPositiveId(record?.id) && isPositiveId(record.device_id)
    && isDeviceText(record.server) && isDeviceText(record.gpu_identifier)
    && isPeriod(record) && isPositiveId(record.version) && isNonemptyText(record.status)
    && typeof record.can_edit === 'boolean' && typeof record.can_cancel === 'boolean'
    && (record.status === 'CANCELLED'
      ? !record.can_edit && !record.can_cancel && isTimestamp(record.cancelled_at)
      : record.cancelled_at === null)
    && (record.min_memory_gb === null || isNonemptyText(record.min_memory_gb))
}

function isStartReasonList(values) {
  return Array.isArray(values) && values.every((reason) =>
    isNonemptyText(reason?.code) && isNonemptyText(reason.message)
    && (reason.contact === undefined || isContact(reason.contact)))
}

function isReservationStartState(record) {
  const optionalTime = (value) => value === null || isTimestamp(value)
  const usage = record.usage
  return typeof record.can_start === 'boolean' && typeof record.start_pending === 'boolean'
    && optionalTime(record.registration_deadline) && optionalTime(record.recovery_at)
    && isStartReasonList(record.start_blockers) && isStartReasonList(record.start_reasons)
    && (usage === null || (isPositiveId(usage?.id) && usage.reservation_id === record.id && isPeriod(usage)
      && ['IN_USE', 'RELEASED'].includes(usage.status) && optionalTime(usage.estimated_end_at)
      && optionalTime(usage.estimate_updated_at)))
}

export async function listReservations(accountId, signal) {
  const payload = await request('reservations', {
    signal, expectedStatus: 200, headers: { 'X-Application-Account': String(accountId) },
  })
  if (!Array.isArray(payload.reservations)
    || !payload.reservations.every((record) => isReservation(record) && isReservationStartState(record))
    || !isTimestamp(payload.server_time) || !Number.isInteger(payload.start_processing_seconds)
    || payload.start_processing_seconds <= 0
    || !Array.isArray(payload.devices) || !payload.devices.every((device) => isDeviceRecord({ ...device, model: null }))) {
    throw new ApiError('RESPONSE_UNREADABLE', '预约读取失败，请重试')
  }
  return payload
}

function isChangeRejection(failure, data) {
  const payload = failure.payload
  if (!isNonemptyText(payload?.message)) return false
  const errors = payload.field_errors
  if (errors !== undefined && (!errors || typeof errors !== 'object' || Array.isArray(errors)
    || !Object.entries(errors).every(([field, message]) => RESERVATION_CHANGE_FIELDS.includes(field)
      && isNonemptyText(message)))) return false
  if (failure.code !== 'RESERVATION_CHANGE_REJECTED') {
    if (failure.code === 'RESERVATION_NOT_FOUND') return failure.status === 404
    return Object.hasOwn(APPLICATION_ERROR_STATUS, failure.code)
      && APPLICATION_ERROR_STATUS[failure.code] === failure.status
      && !['RESERVATION_REJECTED', 'USE_REJECTED'].includes(failure.code)
  }
  if (failure.status !== 409 || !isApplicationResult(payload, data.request_id) || !Array.isArray(payload.conflicts)) {
    return false
  }
  const reason = payload.reason_code
  if (RESERVATION_REJECTION_CODES.has(reason) || isTerminalReservationChange(reason) || reason === 'STALE_RESERVATION') {
    return payload.conflicts.length === 0
  }
  const bounds = scheduledBounds(data)
  return !!bounds && RESERVATION_CONFLICT_CODES.has(reason)
    && payload.conflicts.some((conflict) => conflict?.code === reason)
    && conflictsWithin(payload.conflicts, bounds)
}

export async function changeReservation(accountId, reservationId, data, csrfSignal) {
  let payload
  try {
    payload = { ...data, request_id: crypto.randomUUID() }
  } catch {
    throw new ApiError('APPLICATION_NOT_SENT', '无法生成修改请求编号，请重试')
  }
  let sent = false
  try {
    const result = await write('PATCH', `reservations/${reservationId}`, payload, {
      applicationAccount: accountId,
      expectedStatus: 200,
      csrfSignal,
      beforeSend: () => { sent = true },
    })
    const record = result.reservation
    const bounds = periodBounds(record, data.duration_minutes)
    if (result.code === 'RESERVATION_CHANGED' && isApplicationResult(result, payload.request_id)
      && isReservation(record) && record.id === reservationId && record.device_id === data.device_id
      && record.version === data.version + 1 && bounds?.start === timestampMicroseconds(data.start_at)) {
      return result
    }
  } catch (failure) {
    if (!sent) throw failure
    if (isChangeRejection(failure, payload)) throw failure
  }
  throw new ApiError('RESERVATION_CHANGE_UNCONFIRMED', '修改结果还没确认，请刷新预约查看当前记录')
}

export async function cancelReservation(accountId, reservation, csrfSignal) {
  let sent = false
  try {
    const result = await write('POST', `reservations/${reservation.id}/cancel`, { version: reservation.version }, {
      applicationAccount: accountId,
      expectedStatus: 200,
      csrfSignal,
      beforeSend: () => { sent = true },
    })
    const record = result.reservation
    if (result.code === 'RESERVATION_CANCELLED' && isNonemptyText(result.message)
      && isReservation(record) && record.id === reservation.id
      && record.status === 'CANCELLED' && record.version === reservation.version + 1
      && !record.can_cancel && !record.can_edit
      && record.device_id === reservation.device_id
      && timestampMicroseconds(record.start_at) === timestampMicroseconds(reservation.start_at)
      && timestampMicroseconds(record.end_at) === timestampMicroseconds(reservation.end_at)) {
      return result
    }
  } catch (failure) {
    if (!sent || (Object.hasOwn(CANCELLATION_ERROR_STATUS, failure.code)
      && CANCELLATION_ERROR_STATUS[failure.code] === failure.status && isNonemptyText(failure.payload?.message))) {
      throw failure
    }
  }
  throw new ApiError('RESERVATION_CANCEL_UNCONFIRMED', '取消结果还没确认，请刷新预约查看当前记录')
}

export async function startReservation(accountId, reservation, estimatedEnd, csrfSignal) {
  let requestId
  try {
    requestId = crypto.randomUUID()
  } catch {
    throw new ApiError('APPLICATION_NOT_SENT', '无法生成登记编号，请重试')
  }
  const data = { version: reservation.version, request_id: requestId }
  if (estimatedEnd) data.estimated_end_at = beijingStart(estimatedEnd)
  let sent = false
  try {
    const result = await write('POST', `reservations/${reservation.id}/start`, data, {
      applicationAccount: accountId,
      expectedStatus: (payload) => payload?.code === 'RESERVATION_START_PENDING' ? 202 : 200,
      csrfSignal,
      beforeSend: () => { sent = true },
    })
    if (result.code === 'RESERVATION_START_PENDING' && result.request_id === data.request_id
      && isNonemptyText(result.message)) return result
    const record = result.reservation
    const usage = result.usage
    const actualStart = timestampMicroseconds(usage?.start_at)
    const originalStart = timestampMicroseconds(reservation.start_at)
    const originalEnd = timestampMicroseconds(reservation.end_at)
    if (result.code === 'RESERVATION_STARTED' && result.request_id === data.request_id
      && isNonemptyText(result.message) && isReservation(record) && record.id === reservation.id
      && record.status === 'STARTED' && record.device_id === reservation.device_id
      && record.version === reservation.version + 1
      && timestampMicroseconds(record.start_at) === originalStart
      && timestampMicroseconds(record.end_at) === originalEnd
      && isPositiveId(usage?.id) && usage.reservation_id === reservation.id && usage.device_id === reservation.device_id
      && usage.status === 'IN_USE' && (usage.estimated_end_at === null || isTimestamp(usage.estimated_end_at))
      && actualStart !== null && originalStart <= actualStart && actualStart < originalEnd
      && timestampMicroseconds(usage.end_at) === originalEnd) return result
  } catch (failure) {
    if (!sent || (Object.hasOwn(START_ERROR_STATUS, failure.code)
      && START_ERROR_STATUS[failure.code] === failure.status && isNonemptyText(failure.payload?.message)
      && (failure.code !== 'RESERVATION_START_REJECTED'
        || (failure.payload.request_id === data.request_id && isNonemptyText(failure.payload.reason_code)
          && (failure.payload.blockers === undefined || isStartReasonList(failure.payload.blockers)))))) throw failure
  }
  throw new ApiError('RESERVATION_START_UNCONFIRMED', '登记开始结果还没确认，请刷新预约查看当前记录')
}

function isUseRecord(use) {
  const optionalTime = (value) => value === null || isTimestamp(value)
  return isPositiveId(use?.id) && isPositiveId(use.device_id)
    && (use.reservation_id === null || isPositiveId(use.reservation_id))
    && isDeviceText(use.server) && isDeviceText(use.gpu_identifier) && isPeriod(use)
    && timestampMicroseconds(use.start_at) < timestampMicroseconds(use.end_at)
    && isTimestamp(use.initial_confirmed_end_at)
    && Number.isFinite(use.initial_confirmed_duration_minutes) && use.initial_confirmed_duration_minutes > 0
    && Number.isInteger(use.approved_extension_minutes) && use.approved_extension_minutes >= 0
    && use.confirmed_duration_minutes === use.initial_confirmed_duration_minutes + use.approved_extension_minutes
    && Number.isInteger(use.remaining_extension_minutes) && use.remaining_extension_minutes >= 0
    && timestampMicroseconds(use.end_at) - timestampMicroseconds(use.initial_confirmed_end_at)
      === BigInt(use.approved_extension_minutes) * 60n * 1000000n
    && optionalTime(use.estimated_end_at) && optionalTime(use.estimate_updated_at)
    && (use.estimated_end_at === null || use.estimate_updated_at !== null)
    && (use.release_event_id === null || isPositiveId(use.release_event_id))
    && (use.status === 'IN_USE' ? use.released_at === null
      : use.status === 'RELEASED' && isTimestamp(use.released_at)
        && timestampMicroseconds(use.released_at) >= timestampMicroseconds(use.start_at))
}

export async function listUses(accountId, signal) {
  const payload = await request('uses', {
    signal, expectedStatus: 200, headers: { 'X-Application-Account': String(accountId) },
  })
  if (!Array.isArray(payload.uses) || !payload.uses.every(isUseRecord)) {
    throw new ApiError('RESPONSE_UNREADABLE', '用卡记录读取失败，请重试')
  }
  return payload.uses
}

async function writeUse(accountId, use, estimatedEndAt, csrfSignal) {
  const release = estimatedEndAt === undefined
  const expectedCode = release ? 'USE_RELEASED' : 'USE_ESTIMATE_UPDATED'
  let sent = false
  try {
    const reply = await write(release ? 'POST' : 'PATCH', `uses/${use.id}/${release ? 'release' : 'estimate'}`,
      release ? {} : { estimated_end_at: estimatedEndAt }, {
        applicationAccount: accountId, expectedStatus: 200, csrfSignal,
        beforeSend: () => { sent = true },
      })
    const current = reply.usage
    if (reply.code === expectedCode && isUseRecord(current) && current.id === use.id
      && current.device_id === use.device_id && current.reservation_id === use.reservation_id
      && timestampMicroseconds(current.start_at) === timestampMicroseconds(use.start_at)
      && timestampMicroseconds(current.end_at) >= timestampMicroseconds(use.end_at)
      && timestampMicroseconds(current.initial_confirmed_end_at) === timestampMicroseconds(use.initial_confirmed_end_at)
      && (release ? current.status === 'RELEASED' : current.status === 'IN_USE'
        && timestampMicroseconds(current.estimated_end_at) === timestampMicroseconds(estimatedEndAt))) {
      return current
    }
  } catch (failure) {
    if (!sent || (failure.status >= 400 && failure.status < 500 && isNonemptyText(failure.payload?.message))) throw failure
  }
  throw new ApiError('USE_RESULT_UNCONFIRMED', release
    ? '释放结果还没确认，可以刷新记录或重试这次释放'
    : '预计结束的更新结果还没确认，请刷新用卡核对')
}

export function estimateUse(accountId, use, estimatedEndAt, signal) {
  return writeUse(accountId, use, estimatedEndAt, signal)
}

export function releaseUse(accountId, use, signal) {
  return writeUse(accountId, use, undefined, signal)
}

function extensionStorageKey(accountId, usageId, requestId) {
  return `gpu-use-extension:${accountId}:${usageId}:${requestId}`
}

export function savedUseExtensions(accountId, usageId) {
  const prefix = `gpu-use-extension:${accountId}:${usageId}:`
  const saved = []
  try {
    for (let index = 0; index < localStorage.length; index += 1) {
      const key = localStorage.key(index)
      if (!key?.startsWith(prefix)) continue
      try {
        const data = JSON.parse(localStorage.getItem(key))
        if (data && key === extensionStorageKey(accountId, usageId, data.request_id)
          && /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(data.request_id)
          && isTimestamp(data.expected_end_at) && /^[1-9][0-9]*$/.test(String(data.duration_minutes))) saved.push(data)
      } catch { /* Other saved requests remain recoverable if one entry is damaged. */ }
    }
  } catch { /* Opening a fresh form remains possible when browser storage is unavailable. */ }
  return saved
}

function isExtensionRejection(payload, data, bounds) {
  if (payload?.request_id !== data.request_id || !isTimestamp(payload.received_at)
    || !isTimestamp(payload.decided_at) || !Number.isInteger(payload.remaining_extension_minutes)
    || payload.remaining_extension_minutes < 0 || !Array.isArray(payload.conflicts) || !bounds
    || !conflictsWithin(payload.conflicts, bounds)
    || !payload.conflicts.every((conflict) => conflict.source === undefined
      || (isNonemptyText(conflict.source?.type) && isPositiveId(conflict.source.id)
        && isPositiveId(conflict.source.device_id)))) return false
  const nonConflictReasons = new Set(['EXTENSION_DEADLINE_PASSED', 'USE_NOT_ACTIVE', 'STALE_USE_END',
    'DURATION_LIMIT', 'END_OUT_OF_RANGE'])
  if (nonConflictReasons.has(payload.reason_code)) return payload.conflicts.length === 0
  if (['FAULT', 'WAITING_PRIORITY'].includes(payload.reason_code)) return true
  return RESERVATION_CONFLICT_CODES.has(payload.reason_code)
    && payload.conflicts.some((conflict) => conflict.code === payload.reason_code)
}

export async function extendUse(accountId, use, data, csrfSignal) {
  const storageKey = extensionStorageKey(accountId, use.id, data.request_id)
  const duration = /^[1-9][0-9]*$/.test(String(data.duration_minutes)) ? BigInt(data.duration_minutes) : null
  const start = timestampMicroseconds(data.expected_end_at)
  const bounds = start !== null && duration !== null ? { start, end: start + duration * 60_000_000n } : null
  let sent = false
  try {
    const reply = await write('POST', `uses/${use.id}/extend`, data, {
      applicationAccount: accountId, expectedStatus: 200, csrfSignal,
      beforeSend: () => {
        try {
          localStorage.setItem(storageKey, JSON.stringify(data))
        } catch {
          throw new ApiError('REQUEST_NOT_SAVED', '无法保存续用请求编号，请检查浏览器存储后重试')
        }
        sent = true
      },
    })
    const current = reply.usage
    if (bounds && reply.code === 'USE_EXTENDED' && reply.request_id === data.request_id
      && isTimestamp(reply.received_at) && isTimestamp(reply.decided_at)
      && isUseRecord(current) && current.id === use.id && current.device_id === use.device_id
      && current.reservation_id === use.reservation_id
      && timestampMicroseconds(current.start_at) === timestampMicroseconds(use.start_at)
      && timestampMicroseconds(current.end_at) === bounds.end
      && reply.approved_minutes === Number(data.duration_minutes)
      && reply.confirmed_duration_minutes === current.confirmed_duration_minutes) {
      clearSavedApplication(storageKey)
      return reply
    }
  } catch (failure) {
    if (!sent) throw failure
    const rejection = failure.payload
    const statusByCode = { INVALID_INPUT: 400, AUTH_REQUIRED: 401, SESSION_EXPIRED: 401, FORBIDDEN: 403,
      CSRF_FAILED: 403, SESSION_CHANGED: 409, USE_NOT_FOUND: 404, REQUEST_ID_ALREADY_USED: 409,
      USE_EXTENSION_REJECTED: 409, METHOD_NOT_ALLOWED: 405 }
    const definite = statusByCode[failure.code] === failure.status
      && isNonemptyText(rejection?.message)
      && (failure.code !== 'USE_EXTENSION_REJECTED' || isExtensionRejection(rejection, data, bounds))
    if (definite) {
      failure.extensionSettled = ['USE_EXTENSION_REJECTED', 'INVALID_INPUT', 'REQUEST_ID_ALREADY_USED'].includes(failure.code)
      if (failure.extensionSettled) clearSavedApplication(storageKey)
      throw failure
    }
  }
  throw new ApiError('USE_EXTENSION_UNCONFIRMED', '续用结果还没确认，保留原编号，可重试原续用申请')
}

function isApplicationRejection(failure, data) {
  if (APPLICATION_ERROR_STATUS[failure.code] !== failure.status || !isNonemptyText(failure.payload?.message)) return false
  if (!['RESERVATION_REJECTED', 'USE_REJECTED'].includes(failure.code)) return true
  const scheduled = data.start_mode === 'scheduled'
  if (failure.code !== (scheduled ? 'RESERVATION_REJECTED' : 'USE_REJECTED')) return false
  const payload = failure.payload
  if (!isApplicationResult(payload, data.request_id) || !Array.isArray(payload.conflicts)) return false
  const handoff = !scheduled && HANDOFF_REJECTION_CODES.has(payload.reason_code)
  const bounds = scheduled ? scheduledBounds(data) : periodBounds(payload.requested_period, data.duration_minutes)
  if (!bounds || (!scheduled && ((payload.contact !== undefined && !isContact(payload.contact))
    || (payload.waiting_option !== undefined && typeof payload.waiting_option !== 'boolean')))) return false
  const ordinaryReasons = scheduled ? RESERVATION_REJECTION_CODES : USE_REJECTION_CODES
  if (ordinaryReasons.has(payload.reason_code)) return payload.conflicts.length === 0
  const waitingPriority = !scheduled && payload.reason_code === 'WAITING_PRIORITY'
  if (!handoff && !waitingPriority && !payload.conflicts.some((conflict) => conflict?.code === payload.reason_code)) return false
  return conflictsWithin(payload.conflicts, bounds)
}

function clearSavedApplication(storageKey) {
  try {
    localStorage.removeItem(storageKey)
    preparedApplications.delete(storageKey)
    dispatchedApplications.delete(storageKey)
    window.dispatchEvent(new Event('gpu-applications-changed'))
  } catch {
    // A storage error must not obscure a definite server response.
  }
}

const preparedApplications = new Set()
const dispatchedApplications = new Set()

export async function applyForDevice(accountId, data, csrfSignal, onDispatch) {
  const options = { applicationAccount: accountId, expectedStatus: [200, 202], csrfSignal }
  let sent = false
  let payload
  try {
    payload = { ...data }
    if (!/^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(payload.request_id)) {
      throw new Error('Missing explicit request identity')
    }
  } catch {
    throw new ApiError('APPLICATION_NOT_SENT', '无法生成用卡申请请求编号，请重试')
  }
  const kind = data.start_mode === 'scheduled' ? 'scheduled' : 'immediate'
  const storageKey = `gpu:${kind}-application:${accountId}:${payload.request_id}`
  let firstDispatch = false
  try {
    firstDispatch = !dispatchedApplications.has(storageKey)
      && (preparedApplications.has(storageKey) || localStorage.getItem(storageKey) === null)
    localStorage.setItem(storageKey, JSON.stringify(payload))
    preparedApplications.add(storageKey)
    window.dispatchEvent(new Event('gpu-applications-changed'))
  } catch {
    throw new ApiError('APPLICATION_NOT_SENT', '无法保存原申请编号，请检查浏览器存储后重试')
  }
  options.beforeSend = () => {
    sent = true
    dispatchedApplications.add(storageKey)
    onDispatch?.()
  }
  try {
    const result = await write('POST', 'applications', payload, options)
    if (isApplicationPending(result, payload)) return result
    if (isConfirmation(result, payload)) {
      clearSavedApplication(storageKey)
      return result
    }
  } catch (failure) {
    if (!sent) throw failure
    if (isApplicationRejection(failure, payload)) {
      if (['RESERVATION_REJECTED', 'USE_REJECTED'].includes(failure.code)) clearSavedApplication(storageKey)
      if (firstDispatch && failure.code === 'INVALID_INPUT' && failure.status === 400
        && !failure.payload.request_id && !failure.payload.sequence
        && failure.payload.field_errors && Object.keys(failure.payload.field_errors).length > 0
        && Object.entries(failure.payload.field_errors).every(([field, message]) =>
          ['request_id', 'device_id', ...SEARCH_FIELDS].includes(field) && isNonemptyText(message))) {
        clearSavedApplication(storageKey)
        failure.applicationUnaccepted = true
      }
      throw failure
    }
  }
  throw new ApiError('APPLICATION_UNCONFIRMED', '结果还没确认')
}

function applicationStorageKey(accountId, data) {
  return `gpu:${data.start_mode === 'scheduled' ? 'scheduled' : 'immediate'}-application:${accountId}:${data.request_id}`
}

function sameApplicationInput(left, right) {
  const fields = ['device_id', 'min_memory_gb', 'duration_minutes', 'start_mode', 'start_at']
  return fields.every((field) => left[field] === right[field])
}

export function readApplicationCache(accountId) {
  const saved = []
  let damaged = false
  let unreadable = false
  try {
    for (let index = 0; index < localStorage.length; index++) {
      const key = localStorage.key(index)
      if (!['scheduled', 'immediate'].some((kind) => key?.startsWith(`gpu:${kind}-application:${accountId}:`))) continue
      try {
        const data = JSON.parse(localStorage.getItem(key))
        if (data && key === applicationStorageKey(accountId, data) && isPositiveId(data.device_id)
          && ['scheduled', 'now'].includes(data.start_mode)
          && /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(data.request_id)
          && typeof data.min_memory_gb === 'string' && typeof data.duration_minutes === 'string'
          && (data.start_mode === 'now' ? data.start_at === undefined : isTimestamp(data.start_at))) saved.push(data)
        else damaged = true
      } catch (failure) {
        if (failure instanceof SyntaxError) damaged = true
        else unreadable = true
      }
    }
  } catch { unreadable = true }
  return { entries: saved, warning: unreadable
    ? '无法完整读取浏览器原申请记录，内容已保留，请检查存储后重试。'
    : damaged ? '部分原申请记录已损坏，原内容已保留；其他申请仍可查询。' : '' }
}

export function savedApplications(accountId) { return readApplicationCache(accountId).entries }

export function acceptOriginalApplication(accountId, data, result) {
  if (isTerminalApplication(result, data)) clearSavedApplication(applicationStorageKey(accountId, data))
}

function isApplicationPending(result, data) {
  const bounds = periodBounds(result, data.duration_minutes)
  return result?.code === 'APPLICATION_PENDING' && isApplicationResult(result, data.request_id)
    && result.message === '处理中' && !!bounds
    && (data.start_mode !== 'scheduled' || bounds.start === timestampMicroseconds(data.start_at))
}

function isTerminalApplication(result, data) {
  return isConfirmation(result, data) || isApplicationRejection({
    code: result?.code, status: 409, payload: result,
  }, data) && ['RESERVATION_REJECTED', 'USE_REJECTED'].includes(result?.code)
}

export async function queryOriginalApplication(accountId, data, signal) {
  const record = await request(`applications/${data.request_id}`, {
    signal, expectedStatus: 200, headers: { 'X-Application-Account': String(accountId) },
  })
  const bounds = periodBounds(record, data.duration_minutes)
  const optionalTime = (value) => value === null || isTimestamp(value)
  const original = record.original_payload
  if (record.request_id !== data.request_id || !isPositiveId(record.sequence)
    || record.start_mode !== data.start_mode || original?.request_id !== data.request_id
    || !sameApplicationInput(original, data) || !isTimestamp(record.received_at) || !bounds
    || (data.start_mode === 'scheduled' ? bounds.start !== timestampMicroseconds(data.start_at)
      : bounds.start !== timestampMicroseconds(record.received_at))
    || !optionalTime(record.recovery_started_at) || !optionalTime(record.recovery_deadline)
    || (record.recovery_deadline !== null && record.recovery_started_at === null)
    || (record.recovery_deadline !== null
      && timestampMicroseconds(record.recovery_deadline) <= timestampMicroseconds(record.recovery_started_at))
    || (record.status === 'PROCESSING' ? record.result !== null
      : !['CONFIRMED', 'REJECTED'].includes(record.status) || !isTerminalApplication(record.result, data)
        || record.result.sequence !== record.sequence
        || (record.status === 'CONFIRMED') !== isConfirmation(record.result, data))
    || (record.status === 'CONFIRMED' && !['reservation', 'usage'].some((key) =>
      record.result[key] && timestampMicroseconds(record.result[key].start_at) === bounds.start
        && timestampMicroseconds(record.result[key].end_at) === bounds.end))
    || (record.status === 'REJECTED' && data.start_mode === 'now'
      && (timestampMicroseconds(record.result.requested_period?.start_at) !== bounds.start
        || timestampMicroseconds(record.result.requested_period?.end_at) !== bounds.end))) {
    throw new ApiError('RESPONSE_UNREADABLE', '原请求回执尚未核对，请保留原编号重查')
  }
  return record
}

function matchesQueriedOriginal(result, data, original) {
  if (!original) return true
  if (result.sequence !== original.sequence) return false
  const period = result.code === 'APPLICATION_PENDING' ? result
    : result.reservation ?? result.usage ?? result.requested_period
  const bounds = period ? periodBounds(period, data.duration_minutes) : scheduledBounds(data)
  return !!bounds && bounds.start === timestampMicroseconds(original.start_at)
    && bounds.end === timestampMicroseconds(original.end_at)
}

export async function retryOriginalApplication(accountId, data, csrfSignal, resend = false, knownOriginal = null) {
  const original = knownOriginal ?? (resend ? null : await queryOriginalApplication(accountId, data, csrfSignal))
  try {
    const result = await write('POST', resend ? 'applications' : `applications/${data.request_id}/retry`, data, {
      applicationAccount: accountId, csrfSignal, expectedStatus: [200, 202],
    })
    if ((isApplicationPending(result, data) || isConfirmation(result, data))
      && matchesQueriedOriginal(result, data, original)) return result
  } catch (failure) {
    if (isApplicationRejection(failure, data)) {
      if (['RESERVATION_REJECTED', 'USE_REJECTED'].includes(failure.code)) {
        if (matchesQueriedOriginal(failure.payload, data, original)) return failure.payload
        throw new ApiError('APPLICATION_UNCONFIRMED', '原请求回执不一致，原编号和参数已保留')
      }
      throw failure
    }
    if (['AUTH_REQUIRED', 'SESSION_EXPIRED', 'SESSION_CHANGED', 'FORBIDDEN', 'CSRF_FAILED',
      'APPLICATION_NOT_FOUND', 'NETWORK_ERROR'].includes(failure.code)) throw failure
  }
  throw new ApiError('APPLICATION_UNCONFIRMED', '结果还没确认，原编号和参数已保留')
}

const WAIT_STATUSES = new Set(['WAITING', 'READY', 'PROCESSING', 'AFFECTED', 'CLAIMED', 'CLOSED', 'CANCELLED'])
const WAIT_REASONS = new Set(['WAIT_QUOTA_OCCUPIED', 'MAINTENANCE', 'FAULT', 'DEVICE_NOT_FOUND'])
const UUID_PATTERN = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i
function waitKey(accountId, requestId) { return `gpu:wait-request:${accountId}:${requestId}` }
export function canonicalWaitId(value) { return typeof value === 'string' && UUID_PATTERN.test(value) ? value.toLowerCase() : null }
export function isWaitDuration(value, maximum = Number.MAX_SAFE_INTEGER) {
  if (typeof value === 'number') return Number.isSafeInteger(value) && value >= 1 && value <= maximum
  if (typeof value !== 'string' || !/^\+?[0-9]+$/.test(value)) return false
  const digits = value.replace(/^\+?0*/, '')
  return digits.length > 0 && digits.length <= 16 && Number.isSafeInteger(Number(digits)) && Number(digits) <= maximum
}
function sameWaitInput(left, right) {
  return !!left && Object.keys(left).length === 3 && Object.keys(right).length === 3
    && ['request_id', 'device_id', 'duration_minutes'].every((field) => left[field] === right[field])
}
export function isWaitInput(data) {
  if (!data || Object.keys(data).length !== 3 || typeof data.request_id !== 'string'
    || !UUID_PATTERN.test(data.request_id) || !isPositiveId(data.device_id)) return false
  return isWaitDuration(data.duration_minutes)
}
function sameWaitResult(left, right) {
  if (!left || !right || left.code !== right.code || canonicalWaitId(left.request_id) !== canonicalWaitId(right.request_id)
    || left.message !== right.message || left.reason_code !== right.reason_code) return false
  if (left.code === 'WAIT_REJECTED') return JSON.stringify(left.issue ?? null) === JSON.stringify(right.issue ?? null)
  return ['id', 'device_id', 'server', 'gpu_identifier', 'duration_minutes', 'status', 'registered_at', 'sequence', 'request_id']
    .every((field) => field === 'request_id'
      ? canonicalWaitId(left.wait?.[field]) === canonicalWaitId(right.wait?.[field]) : left.wait?.[field] === right.wait?.[field])
}
function isWaitRecord(record, historical = false) {
  const optional = (value, check) => historical && value === null || check(value)
  return !!record && isPositiveId(record.id) && isPositiveId(record.device_id)
    && isDeviceText(record.server) && isDeviceText(record.gpu_identifier) && WAIT_STATUSES.has(record.status)
    && optional(record.duration_minutes, (value) => Number.isSafeInteger(value) && value >= 1)
    && optional(record.sequence, isPositiveId) && optional(record.registered_at, isTimestamp)
    && optional(record.request_id, (value) => typeof value === 'string' && UUID_PATTERN.test(value))
    && (record.allocation == null || isClaimAllocation(record.allocation, record, historical && record.duration_minutes === null))
}

function isClaimAllocation(value, wait = null, unknownDuration = false) {
  if (!value || !isPositiveId(value.id) || !isPositiveId(value.wait_id) || !isPositiveId(value.device_id)
    || !isDeviceText(value.server) || !isDeviceText(value.gpu_identifier)
    || !(isPositiveId(value.duration_minutes) || unknownDuration && value.duration_minutes === null)
    || !['READY', 'PROCESSING', 'CLOSED'].includes(value.status)
    || !isTimestamp(value.visible_at) || !isTimestamp(value.expires_at)
    || !isPositiveId(value.window_seconds) || !isPeriod(value) || !isPositiveId(value.notification_id)
    || !isNonemptyText(value.notification) || value.detail_url !== `/api/claim-allocations/${value.id}/`
    || !(value.eligible_since === null || isTimestamp(value.eligible_since))) return false
  const visible = timestampMicroseconds(value.visible_at)
  const hasReceipt = value.received_at !== null || value.processing_deadline !== null
  if (hasReceipt && (!isTimestamp(value.received_at) || !isTimestamp(value.processing_deadline)
    || timestampMicroseconds(value.received_at) < visible
    || timestampMicroseconds(value.received_at) >= timestampMicroseconds(value.expires_at)
    || timestampMicroseconds(value.processing_deadline) <= timestampMicroseconds(value.received_at))) return false
  if (value.status === 'CLOSED') {
    if (!isClaimResult(value.result, value) || value.result.code === 'CLAIM_PENDING'
      || value.outcome !== value.result.outcome) return false
  } else if (value.result !== null || value.outcome !== null
    || (value.status === 'READY' && hasReceipt) || (value.status === 'PROCESSING' && !hasReceipt)) return false
  return timestampMicroseconds(value.start_at) === visible
    && timestampMicroseconds(value.expires_at) - visible === BigInt(value.window_seconds) * 1000000n
    && (unknownDuration && value.duration_minutes === null
      ? timestampMicroseconds(value.end_at) > timestampMicroseconds(value.expires_at)
      : timestampMicroseconds(value.end_at) - timestampMicroseconds(value.expires_at) === BigInt(value.duration_minutes) * 60000000n)
    && (!wait || value.wait_id === wait.id && value.device_id === wait.device_id
      && value.server === wait.server && value.gpu_identifier === wait.gpu_identifier
      && value.duration_minutes === wait.duration_minutes && (value.status === wait.status || value.status === 'CLOSED'))
}

function sameClaimJson(left, right) {
  if (left === right) return true
  if (!left || !right || typeof left !== 'object' || typeof right !== 'object'
    || Array.isArray(left) !== Array.isArray(right)) return false
  const keys = Object.keys(left)
  return keys.length === Object.keys(right).length
    && keys.every((key) => Object.hasOwn(right, key) && sameClaimJson(left[key], right[key]))
}

const CLAIM_LOOKUP_PREFIX = 'gpu:claim-allocation:'
const claimLookupKey = (accountId, allocationId) => `${CLAIM_LOOKUP_PREFIX}${accountId}:${allocationId}`
function claimLookupEntry(value, accountId) {
  return value?.account_id === accountId && isClaimAllocation(value.allocation)
    && value.allocation.result === null ? value.allocation : null
}
function cachedClaimAllocation(accountId, allocationId) {
  try {
    return claimLookupEntry(JSON.parse(localStorage.getItem(claimLookupKey(accountId, allocationId))), accountId)
  } catch { return null }
}
function sameClaimIdentity(left, right) {
  return ['id', 'wait_id', 'device_id', 'duration_minutes', 'visible_at', 'expires_at', 'window_seconds',
    'server', 'gpu_identifier', 'start_at', 'end_at', 'notification_id', 'notification']
    .every((field) => left[field] === right[field])
}
function sameKnownClaimReceipt(known, value) {
  return ['received_at', 'processing_deadline'].every((field) => known[field] == null || known[field] === value[field])
}
function knownClaimAllocation(accountId, allocation) {
  const cached = cachedClaimAllocation(accountId, allocation.id)
  if (!cached) return allocation
  if (!sameClaimIdentity(cached, allocation) || !['received_at', 'processing_deadline'].every((field) =>
    cached[field] == null || allocation[field] == null || cached[field] === allocation[field])) {
    throw new ApiError('CLAIM_UNCONFIRMED', '原领取分配或已知受理时限不一致，请核查原结果')
  }
  return { ...allocation, received_at: allocation.received_at ?? cached.received_at,
    processing_deadline: allocation.processing_deadline ?? cached.processing_deadline }
}
function claimLookupChanged() { window.dispatchEvent(new Event('gpu-claim-cache-changed')) }
function retainClaimLookup(accountId, allocation) {
  const known = knownClaimAllocation(accountId, allocation)
  const cached = cachedClaimAllocation(accountId, allocation.id)
  const snapshot = allocation.received_at == null && cached?.received_at != null ? cached : allocation
  if (!isClaimAllocation(snapshot) || snapshot.result !== null || !sameKnownClaimReceipt(known, snapshot)) {
    throw new ApiError('CLAIM_UNCONFIRMED', '原领取分配尚未核对，请核查原结果')
  }
  try {
    localStorage.setItem(claimLookupKey(accountId, allocation.id), JSON.stringify({ account_id: accountId, allocation: snapshot }))
    claimLookupChanged()
  } catch { throw new ApiError('CLAIM_NOT_SAVED', '无法保存原领取分配，请检查浏览器存储后重试') }
  return known
}
function verifiedClaimResult(accountId, allocation, result) {
  if (result.code === 'CLAIM_PENDING') {
    // The original identity was saved before dispatch. If a later cache update
    // fails, that original lookup remains available rather than being cleared.
    try { retainClaimLookup(accountId, { ...allocation, status: 'PROCESSING', outcome: null, result: null,
      received_at: result.received_at, processing_deadline: result.processing_deadline }) } catch { /* Keep original ID. */ }
  } else {
    try { localStorage.removeItem(claimLookupKey(accountId, allocation.id)); claimLookupChanged() } catch { /* Keep lookup. */ }
  }
}
export function readClaimLookups(accountId) {
  const allocations = []
  let warning = ''
  try {
    for (let index = 0; index < localStorage.length; index++) {
      const key = localStorage.key(index)
      if (!key?.startsWith(`${CLAIM_LOOKUP_PREFIX}${accountId}:`)) continue
      try {
        const allocation = claimLookupEntry(JSON.parse(localStorage.getItem(key)), accountId)
        if (!allocation || key !== claimLookupKey(accountId, allocation.id)) throw new Error('Damaged claim lookup')
        allocations.push(allocation)
      } catch { warning = '部分原领取分配记录已损坏，原内容已保留；其他原分配仍可核查。' }
    }
  } catch { warning = '无法读取原领取分配记录，请检查浏览器存储后重试。' }
  return { allocations, warning }
}

export async function queryClaimAllocation(accountId, allocation, signal) {
  allocation = knownClaimAllocation(accountId, allocation)
  const reply = await request(`claim-allocations/${allocation.id}`, { signal, expectedStatus: 200,
    headers: { 'X-Application-Account': String(accountId) } })
  if (!isTimestamp(reply.server_time) || !isClaimAllocation(reply.allocation)
    || !sameClaimIdentity(reply.allocation, allocation) || !sameKnownClaimReceipt(allocation, reply.allocation)
    || typeof reply.within_window !== 'boolean' || !isNonemptyText(reply.message)
    || typeof reply.processing !== 'boolean'
    || reply.processing !== (reply.allocation.status === 'PROCESSING')
    || !sameClaimJson(reply.result, reply.allocation.result)
    || (allocation.result != null && !sameClaimJson(allocation.result, reply.result))
    || (reply.result !== null && reply.message !== reply.result.message)
    || (reply.within_window && (reply.allocation.status !== 'READY'
      || timestampMicroseconds(reply.server_time) < timestampMicroseconds(reply.allocation.visible_at)
      || timestampMicroseconds(reply.server_time) >= timestampMicroseconds(reply.allocation.expires_at)))) {
    throw new ApiError('RESPONSE_UNREADABLE', '领取信息尚未核对，请刷新本次分配')
  }
  if (reply.result !== null) verifiedClaimResult(accountId, allocation, reply.result)
  else if (reply.processing) verifiedClaimResult(accountId, allocation, { code: 'CLAIM_PENDING',
    received_at: reply.allocation.received_at, processing_deadline: reply.allocation.processing_deadline })
  return reply
}

function isClaimResult(result, allocation) {
  if (!result || result.allocation_id !== allocation.id || !isNonemptyText(result.message)) return false
  if (result.code !== 'CLAIM_CONFIRMED' && result.usage !== undefined) return false
  if (result.code === 'CLAIM_PENDING') {
    return sameKnownClaimReceipt(allocation, result)
      && isTimestamp(result.received_at) && isTimestamp(result.processing_deadline)
      && timestampMicroseconds(result.received_at) >= timestampMicroseconds(allocation.visible_at)
      && timestampMicroseconds(result.received_at) < timestampMicroseconds(allocation.expires_at)
      && timestampMicroseconds(result.processing_deadline) > timestampMicroseconds(result.received_at)
  }
  if (result.code === 'CLAIM_LEGACY_CLOSED') {
    return result.outcome === 'LEGACY_CLOSED' && result.wait_id === allocation.wait_id
      && result.wait_status === null && result.decided_at === null && result.usage === undefined
  }
  if (!isTimestamp(result.decided_at) || result.wait_id !== allocation.wait_id) return false
  if (result.code === 'CLAIM_CONFIRMED') {
    const usage = result.usage
    return result.outcome === 'CLAIMED' && result.wait_status === 'CLAIMED'
      && timestampMicroseconds(result.decided_at) >= timestampMicroseconds(allocation.visible_at)
      && (allocation.received_at == null || (timestampMicroseconds(result.decided_at) >= timestampMicroseconds(allocation.received_at)
        && timestampMicroseconds(result.decided_at) < timestampMicroseconds(allocation.processing_deadline)))
      && isPositiveId(usage?.id) && usage.device_id === allocation.device_id && usage.status === 'IN_USE'
      && usage.server === allocation.server && usage.gpu_identifier === allocation.gpu_identifier
      && isPeriod(usage) && usage.start_at === result.decided_at
      && timestampMicroseconds(usage.end_at) - timestampMicroseconds(usage.start_at) === BigInt(allocation.duration_minutes) * 60000000n
      && usage.reservation_id === null && (usage.estimated_end_at === null || isTimestamp(usage.estimated_end_at))
  }
  const outcomes = { CANCELLED: 'CANCELLED', CLAIM_EXPIRED: 'CLOSED', CLAIM_PROCESSING_TIMEOUT: 'WAITING',
    MAINTENANCE: 'AFFECTED', FAULT: 'AFFECTED', CLAIM_CONFLICT: 'WAITING', HANDOFF_BLOCKED: 'WAITING',
    CLAIM_CLOCK_CHANGED: 'WAITING', CLAIM_ELIGIBILITY_LOST: 'WAITING' }
  return result.code === 'CLAIM_REJECTED' && Object.hasOwn(outcomes, result.outcome)
    && result.wait_status === outcomes[result.outcome]
    && (result.conflicts === undefined || Array.isArray(result.conflicts) && result.conflicts.every((conflict) =>
      isNonemptyText(conflict.code) && isNonemptyText(conflict.message) && isPeriod(conflict.overlap)
      && isPositiveId(conflict.source?.id) && isPositiveId(conflict.source?.device_id)))
}

export async function confirmClaim(accountId, allocation, signal) {
  allocation = retainClaimLookup(accountId, allocation)
  try {
    const result = await write('POST', `claim-allocations/${allocation.id}/claim`, {},
      { applicationAccount: accountId, csrfSignal: signal,
        expectedStatus: (payload) => payload?.code === 'CLAIM_PENDING' ? 202 : 200 })
    if (isClaimResult(result, allocation) && ['CLAIM_CONFIRMED', 'CLAIM_PENDING'].includes(result.code)) {
      verifiedClaimResult(accountId, allocation, result)
      return result
    }
  } catch (failure) {
    if (failure.status === 409 && ['CLAIM_REJECTED', 'CLAIM_LEGACY_CLOSED'].includes(failure.code)
      && isClaimResult(failure.payload, allocation)) {
      verifiedClaimResult(accountId, allocation, failure.payload)
      return failure.payload
    }
    if (['AUTH_REQUIRED', 'SESSION_EXPIRED', 'SESSION_CHANGED', 'FORBIDDEN', 'CSRF_FAILED'].includes(failure.code)) throw failure
  }
  throw new ApiError('CLAIM_UNCONFIRMED', '领取结果还没确认，请核查原分配或按原分配重试')
}
function isWaitTerminal(result, data, original = null) {
  if (!result || canonicalWaitId(result.request_id) !== canonicalWaitId(data.request_id) || !isNonemptyText(result.message)) return false
  if (result.code === 'WAIT_JOINED') {
    if (result.message !== '已加入等待' || !isWaitRecord(result.wait) || result.wait.status !== 'WAITING'
      || canonicalWaitId(result.wait.request_id) !== canonicalWaitId(data.request_id) || result.wait.device_id !== data.device_id
      || result.wait.duration_minutes !== Number(data.duration_minutes)) return false
  } else if (result.code === 'WAIT_REJECTED') {
    if (!WAIT_REASONS.has(result.reason_code)) return false
    if (['MAINTENANCE', 'FAULT'].includes(result.reason_code)) {
      const issue = result.issue
      if (issue?.kind !== result.reason_code || typeof issue.detail !== 'string' || !isTimestamp(issue.start_at)
        || !(issue.end_at === null || isTimestamp(issue.end_at))
        || !(issue.recovered_at === null || isTimestamp(issue.recovered_at))) return false
    }
  } else return false
  return !original || sameWaitResult(result, original.result)
}

export function readWaitCache(accountId) {
  const entries = []
  let warning = ''
  try {
    for (let index = 0; index < localStorage.length; index++) {
      const key = localStorage.key(index)
      if (!key?.startsWith(`gpu:wait-request:${accountId}:`)) continue
      try {
        const data = JSON.parse(localStorage.getItem(key))
        if (!isWaitInput(data) || key !== waitKey(accountId, data.request_id)) throw new Error('Damaged wait input')
        entries.push(data)
      } catch { warning = '部分等待原请求记录已损坏，原内容已保留；其他请求仍可核对。' }
    }
  } catch { warning = '无法读取等待原请求记录，原内容已保留，请检查浏览器存储后重试。' }
  return { entries, warning }
}

function waitCacheChanged() { window.dispatchEvent(new Event('gpu-wait-cache-changed')) }
export function acceptWaitResult(accountId, data, result) {
  if (!isWaitTerminal(result, data)) return false
  clearWaitCache(accountId, data)
  window.dispatchEvent(new CustomEvent('gpu-waits-settled', { detail: { accountId, data, result } }))
  return true
}
export function clearWaitCache(accountId, data) {
  try { localStorage.removeItem(waitKey(accountId, data.request_id)); waitCacheChanged() } catch { /* Keep the result visible. */ }
}

export async function listWaits(accountId, signal) {
  const payload = await request('waits', { signal, expectedStatus: 200,
    headers: { 'X-Application-Account': String(accountId) } })
  if (!isTimestamp(payload.server_time) || !isPositiveId(payload.application_max_duration_minutes) || !Array.isArray(payload.waits)
    || !payload.waits.every((record) => isWaitRecord(record, true))
    || new Set(payload.waits.map((record) => record.id)).size !== payload.waits.length) {
    throw new ApiError('RESPONSE_UNREADABLE', '等待列表尚未核对，请重试读取')
  }
  return payload
}

export async function queryWaitRequest(accountId, data, signal) {
  const record = await request(`wait-requests/${canonicalWaitId(data.request_id)}`, { signal, expectedStatus: 200,
    headers: { 'X-Application-Account': String(accountId) } })
  if (canonicalWaitId(record.request_id) !== canonicalWaitId(data.request_id) || !sameWaitInput(record.original_payload, data)
    || !isWaitTerminal(record.result, data)) {
    throw new ApiError('WAIT_UNCONFIRMED', '原等待回执尚未核对，原编号和参数已保留')
  }
  return record
}

export async function joinWait(accountId, data, signal, original = null) {
  try {
    localStorage.setItem(waitKey(accountId, data.request_id), JSON.stringify(data))
    waitCacheChanged()
  } catch { throw new ApiError('WAIT_NOT_SAVED', '无法保存等待请求编号，请检查浏览器存储后重试') }
  try {
    const result = await write('POST', 'waits', data, { applicationAccount: accountId, csrfSignal: signal, expectedStatus: 201 })
    if (isWaitTerminal(result, data, original) && result.code === 'WAIT_JOINED') return result
  } catch (failure) {
    if (failure.code === 'WAIT_CLOCK_UNCERTAIN' && failure.status === 503
      && canonicalWaitId(failure.payload?.request_id) === canonicalWaitId(data.request_id) && isNonemptyText(failure.payload.message)) throw failure
    if (failure.status === 409 && failure.code === 'WAIT_REJECTED' && isWaitTerminal(failure.payload, data, original)) {
      return failure.payload
    }
    const definite = { INVALID_INPUT: 400, AUTH_REQUIRED: 401, SESSION_EXPIRED: 401, SESSION_CHANGED: 409,
      FORBIDDEN: 403, CSRF_FAILED: 403, REQUEST_ID_ALREADY_USED: 409 }
    if (definite[failure.code] === failure.status && isNonemptyText(failure.payload?.message)) throw failure
  }
  throw new ApiError('WAIT_UNCONFIRMED', '等待结果还没确认，原编号和参数已保留，请查询或原号重试')
}

const CANCEL_CACHE_PREFIX = 'gpu:wait-cancel:'
const cancelKey = (accountId, id) => `${CANCEL_CACHE_PREFIX}${accountId}:${canonicalWaitId(id)}`
const CANCEL_STATUSES = ['WAITING', 'AFFECTED', 'READY', 'PROCESSING']
export function isWaitCancelInput(data) {
  return !!data && isPositiveId(data.wait_id) && !!canonicalWaitId(data.request_id)
    && CANCEL_STATUSES.includes(data.expected_status)
    && (data.expected_allocation_id === null || isPositiveId(data.expected_allocation_id))
    && (data.expected_allocation_id === null ? data.allocation === null
      : isClaimAllocation(data.allocation, null, data.allocation?.duration_minutes === null)
        && data.allocation.id === data.expected_allocation_id && data.allocation.wait_id === data.wait_id)
    && (!['READY', 'PROCESSING'].includes(data.expected_status) || data.expected_allocation_id !== null)
}
function cancelPayload(data) {
  return { request_id: data.request_id, expected_status: data.expected_status, expected_allocation_id: data.expected_allocation_id }
}
function isCancelResult(result, data) {
  if (!result || canonicalWaitId(result.request_id) !== canonicalWaitId(data.request_id) || result.wait_id !== data.wait_id
    || result.expected_status !== data.expected_status || result.expected_allocation_id !== data.expected_allocation_id
    || !isNonemptyText(result.message) || !(isTimestamp(result.decided_at) || result.decided_at === null)) return false
  const original = result.allocation_result
  if (original !== undefined && (!data.allocation || !isClaimResult(original, data.allocation)
    || original.code === 'CLAIM_PENDING' || (data.allocation.result !== null && !sameClaimJson(original, data.allocation.result)))) return false
  if (result.code === 'WAIT_CANCELLED') return result.wait_status === 'CANCELLED'
    && (original === undefined || original.outcome === 'CANCELLED')
    && (!['READY', 'PROCESSING'].includes(data.expected_status) || original?.outcome === 'CANCELLED')
    && (original === undefined || result.decided_at === original.decided_at)
  if (result.code === 'WAIT_CANCEL_NOT_APPLIED') return !!original && original.outcome !== 'CANCELLED'
    && result.wait_status === original.wait_status && result.decided_at === original.decided_at
  return result.code === 'WAIT_CANCEL_STALE' && isTimestamp(result.decided_at) && original === undefined
    && ['WAITING', 'AFFECTED', 'READY', 'PROCESSING', 'CLAIMED', 'CLOSED', 'CANCELLED'].includes(result.wait_status)
}
function cancelCacheChanged() { window.dispatchEvent(new Event('gpu-wait-cancel-cache-changed')) }
export function acceptWaitCancelResult(accountId, data, result) {
  if (!isWaitCancelInput(data) || !isCancelResult(result, data)) return false
  try { localStorage.removeItem(cancelKey(accountId, data.request_id)); cancelCacheChanged() } catch { /* Keep original lookup. */ }
  return true
}
export function readWaitCancelCache(accountId) {
  const entries = []
  let warning = ''
  try {
    for (let index = 0; index < localStorage.length; index++) {
      const key = localStorage.key(index)
      if (!key?.startsWith(`${CANCEL_CACHE_PREFIX}${accountId}:`)) continue
      try {
        const data = JSON.parse(localStorage.getItem(key))
        if (!isWaitCancelInput(data) || key !== cancelKey(accountId, data.request_id)) throw new Error('Invalid cancellation')
        entries.push(data)
      } catch { warning = '部分原取消记录已损坏，原内容已保留；请核对原编号。' }
    }
  } catch { warning = '无法读取原取消记录，请检查浏览器存储后重试。' }
  return { entries, warning }
}
export async function queryWaitCancellation(accountId, data, signal) {
  const record = await request(`wait-cancel-requests/${canonicalWaitId(data.request_id)}`, {
    signal, expectedStatus: 200, headers: { 'X-Application-Account': String(accountId) } })
  if (!isTimestamp(record.server_time) || record.wait_id !== data.wait_id
    || canonicalWaitId(record.request_id) !== canonicalWaitId(data.request_id)
    || !sameClaimJson(record.original_payload, cancelPayload(data)) || !isCancelResult(record.result, data)) {
    throw new ApiError('WAIT_CANCEL_UNCONFIRMED', '原取消结果尚未核对，原编号和目标已保留')
  }
  return record.result
}
export async function cancelWait(accountId, data, signal) {
  if (!isWaitCancelInput(data)) throw new ApiError('WAIT_CANCEL_NOT_SAVED', '原取消目标尚未核对，请刷新')
  try {
    localStorage.setItem(cancelKey(accountId, data.request_id), JSON.stringify(data))
    cancelCacheChanged()
  } catch { throw new ApiError('WAIT_CANCEL_NOT_SAVED', '无法保存原取消编号和目标，请检查浏览器存储后重试') }
  try {
    const result = await write('POST', `waits/${data.wait_id}/cancel`, cancelPayload(data), {
      applicationAccount: accountId, csrfSignal: signal, expectedStatus: 200 })
    if (isCancelResult(result, data) && result.code === 'WAIT_CANCELLED') return result
  } catch (failure) {
    if (failure.status === 409 && ['WAIT_CANCEL_NOT_APPLIED', 'WAIT_CANCEL_STALE'].includes(failure.code)
      && isCancelResult(failure.payload, data)) return failure.payload
    if (['AUTH_REQUIRED', 'SESSION_EXPIRED', 'SESSION_CHANGED', 'FORBIDDEN', 'CSRF_FAILED'].includes(failure.code)) throw failure
    const refusalStatuses = { INVALID_INPUT: 400, WAIT_NOT_FOUND: 404, WAIT_CANCEL_REQUEST_ID_REUSED: 409 }
    if (refusalStatuses[failure.code] === failure.status && isNonemptyText(failure.payload?.message)) throw failure
  }
  throw new ApiError('WAIT_CANCEL_UNCONFIRMED', '取消结果未知，原编号和目标已保留，请查询原结果或同号重试')
}

function isFillFieldList(fields) {
  return Array.isArray(fields) && fields.every((field) => field === 'model' || field === 'memory_gb')
}

function isDeviceWriteResponse(response, payload, method, deviceId) {
  if (!response.ok) {
    return isNonemptyText(payload.code) && DEVICE_WRITE_ERROR_STATUS[payload.code] === response.status
      && isNonemptyText(payload.message)
      && (payload.code !== 'DEVICE_ALREADY_REGISTERED' || isDeviceRecord(payload.device))
  }
  if (!isDeviceRecord(payload.device)) return false
  if (method === 'POST') return response.status === 201
  if (response.status !== 200 || payload.device.id !== deviceId || !isFillFieldList(payload.filled_fields)
    || !isFillFieldList(payload.unchanged_fields) || !isNonemptyText(payload.message)) return false
  const fields = [...payload.filled_fields, ...payload.unchanged_fields]
  return new Set(fields).size === fields.length
}

export async function request(path, { includeDeviceSession = false, deviceWrite = null, expectedStatus, query, signal, ...options } = {}) {
  let response
  try {
    const timeout = AbortSignal.timeout(FETCH_TIMEOUT_MS)
    response = await fetch(`/api/${path}/${query ? `?${query}` : ''}`, {
      credentials: 'same-origin',
      signal: signal ? AbortSignal.any([signal, timeout]) : timeout,
      ...options,
    })
  } catch {
    throw new ApiError('NETWORK_ERROR', '网络连接失败，请重试')
  }

  if (response.status === 204 && !deviceWrite && expectedStatus === undefined) return
  const payload = await response.json().catch(() => null)
  const successStatus = typeof expectedStatus === 'function' ? expectedStatus(payload) : expectedStatus
  const unexpectedStatus = response.ok && successStatus !== undefined && response.status !== successStatus
    && !(Array.isArray(successStatus) && successStatus.includes(response.status))
  if (!payload || unexpectedStatus
    || (deviceWrite && !isDeviceWriteResponse(response, payload, options.method, deviceWrite.deviceId))) {
    throw new ApiError('RESPONSE_UNREADABLE', '请求失败，请重试')
  }
  if (!response.ok) {
    throw new ApiError(payload.code, payload.message || '请求失败，请重试', payload, response.status)
  }
  if (includeDeviceSession) payload.deviceSession = response.headers.get('X-Device-Session')
  return payload
}

export async function write(method, path, data, { deviceSession, deviceId, includeDeviceSession, applicationAccount, expectedStatus, csrfSignal, beforeSend } = {}) {
  const csrf = await request('auth/csrf', { signal: csrfSignal })
  csrfSignal?.throwIfAborted()
  const token = csrf?.csrf_token
  if (typeof token !== 'string' || !/^[0-9A-Za-z]{64}$/.test(token)) {
    throw new ApiError('RESPONSE_UNREADABLE', '请求校验令牌读取失败，请重试')
  }
  const headers = { 'X-CSRFToken': token }
  if (data) headers['Content-Type'] = 'application/json'
  if (deviceSession) headers['X-Device-Session'] = deviceSession
  if (applicationAccount !== undefined) headers['X-Application-Account'] = String(applicationAccount)
  beforeSend?.()

  try {
    return await request(path, {
      method,
      headers,
      body: data ? JSON.stringify(data) : undefined,
      includeDeviceSession,
      expectedStatus,
      deviceWrite: deviceSession ? { deviceId } : null,
    })
  } catch (failure) {
    if (deviceSession && (failure.code === 'NETWORK_ERROR' || failure.code === 'RESPONSE_UNREADABLE')) {
      throw new ApiError('WRITE_UNCONFIRMED', '结果还没确认，请先查看设备记录')
    }
    throw failure
  }
}

function previewTimestamp(value) {
  if (typeof value !== 'string') return false
  const parts = /^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2})(?::(\d{2})(?:\.(\d{1,6}))?)?(Z|[+-](\d{2}):(\d{2}))$/.exec(value)
  if (!parts) return false
  const year = Number(parts[1]), month = Number(parts[2]), day = Number(parts[3])
  const leap = year % 4 === 0 && (year % 100 !== 0 || year % 400 === 0)
  const days = [31, leap ? 29 : 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31]
  return year > 0 && month >= 1 && month <= 12 && day >= 1 && day <= days[month - 1]
    && Number(parts[4]) <= 23 && Number(parts[5]) <= 59 && Number(parts[6] ?? 0) <= 59
    && Number(parts[9] ?? 0) <= 23 && Number(parts[10] ?? 0) <= 59 && isTimestamp(value)
}
function previewPeriod(value) {
  return previewTimestamp(value?.start_at) && previewTimestamp(value?.end_at)
    && timestampMicroseconds(value.start_at) < timestampMicroseconds(value.end_at)
}
function previewPerson(value) {
  return isPositiveId(value?.id) && isNonemptyText(value.name)
    && Object.keys(value).every((key) => ['id', 'name'].includes(key))
}
function samePreviewTime(left, right) {
  return previewTimestamp(left) && previewTimestamp(right) && timestampMicroseconds(left) === timestampMicroseconds(right)
}
function samePreviewPeriod(left, right) {
  return samePreviewTime(left?.start_at, right?.start_at) && samePreviewTime(left?.end_at, right?.end_at)
}
function previewUse(value) {
  return ['released_at', 'estimated_end_at', 'estimate_updated_at', 'release_verified_at'].every((key) =>
    value[key] === null || previewTimestamp(value[key])) && typeof value.release_pending_verification === 'boolean'
    && (value.released_at === null || timestampMicroseconds(value.released_at) >= timestampMicroseconds(value.start_at))
    && (value.estimated_end_at === null || value.estimate_updated_at !== null)
}
// Python str.strip whitespace, including its C0 separators; U+FEFF is content.
export function stripPreviewReason(value) {
  return value.replace(/^[\u0009-\u000d\u001c-\u0020\u0085\u00a0\u1680\u2000-\u200a\u2028\u2029\u202f\u205f\u3000]+|[\u0009-\u000d\u001c-\u0020\u0085\u00a0\u1680\u2000-\u200a\u2028\u2029\u202f\u205f\u3000]+$/g, '')
}
function samePreviewDevice(left, right) {
  return ['id', 'server', 'gpu_identifier', 'model', 'memory_gb'].every((key) => left[key] === right[key])
}
function checkMaintenancePreview(reply, input) {
  if (!reply || reply.preview_only !== true || !previewTimestamp(reply.server_time) || !isDeviceRecord(reply.device)
    || reply.device.id !== input.device_id || !previewPeriod(reply.maintenance)
    || !samePreviewPeriod(reply.maintenance, input) || reply.maintenance.reason !== stripPreviewReason(input.reason)) return false
  const checked = timestampMicroseconds(reply.server_time)
  const base = (row) => isPositiveId(row?.id) && row.device_id === input.device_id
    && previewPerson(row.person) && previewPeriod(row)
  const sorted = (rows) => rows.every((row, index) => index === 0
    || timestampMicroseconds(rows[index - 1].start_at) < timestampMicroseconds(row.start_at)
    || samePreviewTime(rows[index - 1].start_at, row.start_at) && rows[index - 1].id < row.id)
  const unique = (rows, field = 'id') => new Set(rows.map((row) => row[field])).size === rows.length
  for (const key of ['reservations', 'uses', 'holds']) {
    const rows = reply[key]
    if (!Array.isArray(rows) || !rows.every((row) => row && typeof row === 'object')
      || !unique(rows) || !sorted(rows) || !rows.every((row) => {
      if (!base(row) || !previewPeriod(row.overlap)) return false
      const start = timestampMicroseconds(row.start_at) > timestampMicroseconds(input.start_at) ? row.start_at : input.start_at
      const end = timestampMicroseconds(row.end_at) < timestampMicroseconds(input.end_at) ? row.end_at : input.end_at
      if (!samePreviewPeriod(row.overlap, { start_at: start, end_at: end })) return false
      if (key === 'reservations') return row.status === 'CONFIRMED' && isPositiveId(row.version)
      if (key === 'uses') return previewUse(row) && timestampMicroseconds(row.start_at) <= checked
        && (row.released_at === null || timestampMicroseconds(row.released_at) > checked)
      return ['READY', 'PROCESSING'].includes(row.status) && previewTimestamp(row.visible_at) && previewTimestamp(row.expires_at)
        && timestampMicroseconds(row.visible_at) < timestampMicroseconds(row.expires_at)
        && timestampMicroseconds(row.visible_at) <= checked
        && (row.allocation_id === null || isPositiveId(row.allocation_id))
        && ['processing_started_at', 'processing_deadline_at'].every((field) => row[field] === null || previewTimestamp(row[field]))
        && (row.status !== 'PROCESSING' || row.processing_started_at !== null && row.processing_deadline_at !== null
          && timestampMicroseconds(row.processing_started_at) >= timestampMicroseconds(row.visible_at)
          && timestampMicroseconds(row.processing_started_at) < timestampMicroseconds(row.expires_at)
          && timestampMicroseconds(row.processing_started_at) <= checked && timestampMicroseconds(row.processing_deadline_at) > checked)
        && (row.status !== 'READY' || timestampMicroseconds(row.expires_at) > checked || isPositiveId(row.allocation_id))
    })) return false
  }
  if (!Array.isArray(reply.waiting) || !unique(reply.waiting) || !reply.waiting.every((row) =>
    isPositiveId(row?.id) && row.device_id === input.device_id && previewPerson(row.person) && row.status === 'WAITING'
    && (row.registered_at === null || previewTimestamp(row.registered_at))
    && (row.sequence === null || isPositiveId(row.sequence))
    && (row.duration_minutes === null || isPositiveId(row.duration_minutes)))) return false
  // The server's waiting array is the authoritative effective queue order.
  const changes = input.adjustments ?? []
  if (!Array.isArray(reply.adjustments) || reply.adjustments.length !== changes.length || !unique(reply.adjustments, 'reservation_id')
    || !reply.adjustments.every((row, index) => {
      const requested = changes[index]
      if (row?.reservation_id !== requested.reservation_id || !previewPerson(row.person)
        || !isDeviceRecord(row.before?.device) || row.before.device.id !== input.device_id
        || !samePreviewDevice(row.before.device, reply.device)
        || !isPositiveId(row.before.version) || !previewPeriod(row.before)
        || !isDeviceRecord(row.after?.device) || row.after.device.id !== (requested.device_id ?? input.device_id)
        || !previewPeriod(row.after) || !samePreviewPeriod(row.after, requested)
        || row.after.device.id === input.device_id && !samePreviewDevice(row.after.device, reply.device)) return false
      const original = reply.reservations.find((item) => item.id === row.reservation_id)
      if (!original && timestampMicroseconds(row.before.start_at) < timestampMicroseconds(input.end_at)
        && timestampMicroseconds(row.before.end_at) > timestampMicroseconds(input.start_at)) return false
      return !original || original.version === row.before.version && samePreviewPeriod(original, row.before)
        && original.person.id === row.person.id && original.person.name === row.person.name
    })) return false
  return Array.isArray(reply.handoff_blockers) && reply.handoff_blockers.every((row) => row && typeof row === 'object')
    && unique(reply.handoff_blockers) && sorted(reply.handoff_blockers)
    && reply.uses.every((row) => reply.handoff_blockers.some((blocker) => blocker.id === row.id
      && samePreviewPeriod(blocker, row) && blocker.person.id === row.person.id && blocker.person.name === row.person.name
      && ['released_at', 'estimated_end_at', 'estimate_updated_at', 'release_pending_verification', 'release_verified_at']
        .every((field) => blocker[field] === row[field])))
    && reply.handoff_blockers.every((row) => {
      if (!base(row) || !previewUse(row) || timestampMicroseconds(row.start_at) > checked || !Array.isArray(row.reasons)) return false
      if ((row.released_at === null || timestampMicroseconds(row.released_at) > checked)
        && timestampMicroseconds(row.start_at) < timestampMicroseconds(input.end_at)
        && timestampMicroseconds(row.end_at) > timestampMicroseconds(input.start_at)
        && !reply.uses.some((usage) => usage.id === row.id)) return false
      const expected = [
        ...(row.released_at === null || timestampMicroseconds(row.released_at) > checked ? ['USE_NOT_RELEASED'] : []),
        ...(row.release_pending_verification ? ['RELEASE_PENDING_VERIFICATION'] : []),
      ]
      return expected.length > 0 && JSON.stringify(row.reasons) === JSON.stringify(expected)
    })
}

export function isMaintenancePreview(reply, input) {
  try { return checkMaintenancePreview(reply, input) } catch { return false }
}

export async function previewMaintenance(deviceSession, data, signal) {
  const csrf = await request('auth/csrf', { signal, expectedStatus: 200 })
  signal?.throwIfAborted()
  if (typeof csrf?.csrf_token !== 'string' || !/^[0-9A-Za-z]{64}$/.test(csrf.csrf_token)) {
    throw new ApiError('RESPONSE_UNREADABLE', '预览尚未核对，请重试')
  }
  const reply = await request('maintenance/preview', { method: 'POST', expectedStatus: 200, signal,
    headers: { 'X-CSRFToken': csrf.csrf_token, 'X-Device-Session': deviceSession, 'Content-Type': 'application/json' },
    body: JSON.stringify(data) })
  if (!isMaintenancePreview(reply, data)) throw new ApiError('RESPONSE_UNREADABLE', '预览尚未核对，请重试')
  return reply
}

const MAINTENANCE_ERROR_STATUS = {
  FAULT_ALREADY_ACTIVE: 409, FAULT_ALREADY_CLOSED: 409, FAULT_NOT_FOUND: 404, FAULT_REQUEST_NOT_FOUND: 404,
  FAULT_CLOCK_UNCERTAIN: 503,
  INVALID_INPUT: 400, AUTH_REQUIRED: 401, SESSION_EXPIRED: 401,
  FORBIDDEN: 403, CSRF_FAILED: 403, PLAN_NOT_FOUND: 404, DEVICE_NOT_FOUND: 404,
  RESERVATION_NOT_FOUND: 404, METHOD_NOT_ALLOWED: 405,
  ...Object.fromEntries(['SESSION_CHANGED', 'REQUEST_ID_ALREADY_USED', 'PLAN_ALREADY_ACTIVE', 'STALE_VERSION',
    'STALE_DECISION', 'CONFIRMATIONS_REQUIRED', 'ADMIN_RECUSAL_REQUIRED', 'STALE_RESERVATION',
    'RESERVATION_NOT_EDITABLE', 'INVALID_CHANGE_WINDOW', 'INVALID_CHANGE_DURATION', 'INSUFFICIENT_MEMORY',
    'MAINTENANCE_START_PASSED', 'ACTIVATION_TIMEOUT', 'MAINTENANCE_CONFLICT'].map((code) => [code, 409])),
  COORDINATION_UNAVAILABLE: 503,
}
function isMaintenanceMinimum(value) {
  return typeof value === 'string' && /^(?:[0-9]+(?:\.[0-9]+)?|\.[0-9]+)$/.test(value) && /[1-9]/.test(value)
}
function isMaintenanceConflict(row) {
  const types = { RESERVATION_OVERLAP: 'reservation', HOLD_OVERLAP: 'claimhold', USE_OVERLAP: 'deviceuse',
    MAINTENANCE: 'deviceissue', FAULT: 'deviceissue', BATCH_OVERLAP: 'proposed' }
  return !!row && typeof row.code === 'string' && !!types[row.code] && (row.reservation_id === null || isPositiveId(row.reservation_id))
    && row.source?.type === types[row.code] && isPositiveId(row.source.device_id)
    && (isPositiveId(row.source.id) || row.source.type === 'proposed' && row.source.id === null)
    && previewPeriod(row.overlap)
}
function isMaintenanceFeedback(row) {
  return !!row && typeof row.code === 'string' && ['DUE', 'ACTIVATION'].includes(row.kind) && previewTimestamp(row.checked_at)
    && isNonemptyText(row.message) && MAINTENANCE_ERROR_STATUS[row.code] === 409
    && (row.conflicts === undefined || Array.isArray(row.conflicts) && row.conflicts.every(isMaintenanceConflict))
    && (row.code !== 'MAINTENANCE_CONFLICT' || row.conflicts?.length > 0)
}
function isMaintenancePlan(plan, memberId) {
  const version = plan?.current
  if (!isPositiveId(plan?.id) || !['ACTIVE', 'DISPUTED', 'PENDING', 'READY'].includes(plan.status)
    || !isTimestamp(plan.server_time) || !(plan.issue_id === null || isPositiveId(plan.issue_id))
    || (plan.status === 'ACTIVE') !== isPositiveId(plan.issue_id)
    || !isPositiveId(version?.version) || !isDeviceRecord(version.device) || !previewPeriod(version)
    || !isTimestamp(version.created_at) || !isNonemptyText(version.reason)
    || !Array.isArray(version.adjustments) || !Array.isArray(version.decisions)) return false
  const changes = version.adjustments, decisions = version.decisions
  if (!changes.every((row) => !!row && isPositiveId(row.reservation_id) && isPositiveId(row.owner_id)
      && (memberId === undefined || row.owner_id === memberId) && isPositiveId(row.original_version)
      && isDeviceRecord(row.before?.device) && isDeviceRecord(row.after?.device)
      && previewPeriod(row.before) && previewPeriod(row.after) && isMaintenanceMinimum(row.after.min_memory_gb)
      && typeof row.requires_confirmation === 'boolean')
    || new Set(changes.map((row) => row?.reservation_id)).size !== changes.length
    || !decisions.every((d) => !!d && isPositiveId(d.member_id)
      && (memberId === undefined || d.member_id === memberId) && ['PENDING', 'AGREE', 'DISAGREE'].includes(d.decision)
      && Number.isSafeInteger(d.decision_revision) && d.decision_revision >= 0)
    || new Set(decisions.map((d) => d?.member_id)).size !== decisions.length) return false
  const required = new Set(changes.filter((row) => row.requires_confirmation).map((row) => row.owner_id))
  if (required.size !== decisions.length || !decisions.every((d) => required.has(d.member_id))) return false
  if (memberId !== undefined && (decisions.length !== 1 || !required.has(memberId))) return false
  if (plan.issue_id && decisions.some((d) => d.decision !== 'AGREE')) return false
  const status = plan.issue_id ? 'ACTIVE' : decisions.some((d) => d.decision === 'DISAGREE') ? 'DISPUTED'
    : decisions.some((d) => d.decision === 'PENDING') ? 'PENDING' : 'READY'
  return plan.status === status && (memberId !== undefined
    || Array.isArray(plan.feedback) && plan.feedback.every(isMaintenanceFeedback))
}
function isFaultRecord(fault) {
  return isPositiveId(fault?.id) && isPositiveId(fault.device_id) && typeof fault.active === 'boolean'
    && typeof fault.reason === 'string' && typeof fault.repair_result === 'string' && previewTimestamp(fault.start_at)
    && [fault.reported_by_id, fault.repaired_by_id].every((id) => id === null || isPositiveId(id))
    && [fault.end_at, fault.recovered_at].every((at) => at === null || previewTimestamp(at))
    && !(fault.active && fault.recovered_at !== null && fault.repaired_by_id !== null)
}
export function faultDescription(value) {
  // Python str.strip() uses Unicode White_Space plus the four C0 separators.
  return typeof value === 'string' ? value.replace(/^[\p{White_Space}\u001c-\u001f]+|[\p{White_Space}\u001c-\u001f]+$/gu, '') : ''
}
function isFaultResult(reply, data, issueId, code) {
  return !!reply && reply.code === code && reply.request_id === data.request_id && isNonemptyText(reply.message)
    && previewTimestamp(reply.decided_at) && typeof reply.can_handoff === 'boolean'
    && isFaultRecord(reply.fault) && reply.device_id === reply.fault.device_id
    && (issueId ? reply.fault.id === issueId : reply.device_id === data.device_id)
    && (code !== 'FAULT_REPORTED' || reply.fault.active && isPositiveId(reply.fault.reported_by_id)
      && reply.fault.reason === faultDescription(data.reason))
    && (code !== 'FAULT_REPAIRED' || !reply.fault.active && previewTimestamp(reply.fault.recovered_at)
      && isPositiveId(reply.fault.repaired_by_id) && reply.fault.repair_result === faultDescription(data.repair_result))
}
function checkMaintenanceResponse(path, reply, data, memberId) {
  if (path === 'faults' && !data) {
    return Array.isArray(reply?.faults) && reply.faults.every(isFaultRecord)
      && Array.isArray(reply.devices) && reply.devices.every(isDeviceRecord)
      && new Set(reply.faults.map((f) => f.id)).size === reply.faults.length
      && reply.faults.every((f) => reply.devices.some((d) => d.id === f.device_id))
  }
  if (path.startsWith('faults')) {
    const id = Number(path.match(/^faults\/(\d+)\/repair$/)?.[1]) || null
    return isFaultResult(reply, data, id, id ? 'FAULT_REPAIRED' : 'FAULT_REPORTED')
  }
  if (path.endsWith('/activate')) {
    return !!data && reply?.code === 'MAINTENANCE_ACTIVE' && isNonemptyText(reply.message)
      && reply.request_id === data.request_id && reply.version === data.expected_version
      && isPositiveId(reply.issue_id) && isPositiveId(reply.sequence)
      && isTimestamp(reply.received_at) && isTimestamp(reply.activated_at)
      && Array.isArray(reply.changed_reservations) && reply.changed_reservations.every(isReservation)
      && new Set(reply.changed_reservations.map((r) => r.id)).size === reply.changed_reservations.length
  }
  const listing = data === undefined && (path === 'plans' || path === 'confirmations')
  if (listing) return Array.isArray(reply?.plans) && reply.plans.every((p) => isMaintenancePlan(p, memberId))
    && new Set(reply.plans.map((p) => p.id)).size === reply.plans.length
  if (!isMaintenancePlan(reply, memberId)) return false
  const id = path.match(/^(?:plans|confirmations)\/(\d+)/)?.[1]
  if (id !== undefined && reply.id !== Number(id)) return false
  if (path.endsWith('/versions') && reply.current.version <= data.expected_version) return false
  if (path.endsWith('/decision') && (reply.current.version < data.expected_version
    || reply.current.version === data.expected_version && reply.current.decisions[0].decision_revision <= data.decision_revision)) return false
  return true
}
function isMaintenanceError(failure, data) {
  const body = failure.payload
  return !!body && typeof body.code === 'string' && Object.hasOwn(MAINTENANCE_ERROR_STATUS, body.code) && MAINTENANCE_ERROR_STATUS[body.code] === failure.status && isNonemptyText(body.message)
    && (body.request_id === undefined || body.request_id === data?.request_id && !!canonicalWaitId(body.request_id))
    && (body.sequence === undefined || isPositiveId(body.sequence))
    && (body.received_at === undefined || previewTimestamp(body.received_at))
    && (body.field_errors === undefined || !!body.field_errors && !Array.isArray(body.field_errors)
      && typeof body.field_errors === 'object' && Object.values(body.field_errors).every(isNonemptyText))
    && (body.conflicts === undefined || Array.isArray(body.conflicts) && body.conflicts.every(isMaintenanceConflict))
    && (body.code !== 'MAINTENANCE_CONFLICT' || body.conflicts?.length > 0)
}
export async function maintenanceRequest(path, { deviceSession, accountId, data, signal } = {}) {
  const headers = {}
  if (deviceSession) headers['X-Device-Session'] = deviceSession
  if (accountId !== undefined) headers['X-Application-Account'] = String(accountId)
  if (data !== undefined) {
    let csrf
    try { csrf = await request('auth/csrf', { signal, expectedStatus: 200 }) }
    catch (failure) {
      if (!failure.status || isMaintenanceError(failure, data)) throw failure
      throw new ApiError('RESPONSE_UNREADABLE', '维护结果尚未核对，请重新读取')
    }
    signal?.throwIfAborted()
    if (typeof csrf?.csrf_token !== 'string' || !/^[0-9A-Za-z]{64}$/.test(csrf.csrf_token)) {
      throw new ApiError('RESPONSE_UNREADABLE', '校验令牌读取失败，请重试')
    }
    headers['X-CSRFToken'] = csrf.csrf_token
    headers['Content-Type'] = 'application/json'
  }
  let reply
  try {
    reply = await request(`maintenance/${path}`, { method: data === undefined ? 'GET' : 'POST',
      headers, signal, expectedStatus: 200, ...(data === undefined ? {} : { body: JSON.stringify(data) }) })
  } catch (failure) {
    if (['FAULT_ALREADY_ACTIVE', 'FAULT_ALREADY_CLOSED'].includes(failure.code)) {
      const id = Number(path.match(/^faults\/(\d+)\/repair$/)?.[1]) || null
      if (failure.status !== 409 || !isFaultResult(failure.payload, data, id, id ? 'FAULT_ALREADY_CLOSED' : 'FAULT_ALREADY_ACTIVE')) {
        throw new ApiError('RESPONSE_UNREADABLE', '故障处理结果尚未核对')
      }
    }
    if (!failure.status || isMaintenanceError(failure, data)) throw failure
    throw new ApiError('RESPONSE_UNREADABLE', '维护结果尚未核对，请重新读取')
  }
  const memberId = path.startsWith('confirmations') ? accountId : undefined
  let valid = false
  try { valid = checkMaintenanceResponse(path, reply, data, memberId) } catch { /* Invalid data stays unconfirmed. */ }
  if (!valid) throw new ApiError('RESPONSE_UNREADABLE', '维护结果尚未核对，请重新读取')
  return reply
}

const maintenanceWritePrefix = (accountId, scope) => `gpu:${scope}-write:${accountId}:`
function isMaintenanceWrite(entry, accountId, scope) {
  if (!entry || entry.account_id !== accountId || !isPositiveId(accountId)
    || Object.keys(entry).some((key) => !['account_id', 'path', 'data'].includes(key))
    || typeof entry.path !== 'string'
    || !entry.data || Array.isArray(entry.data) || !canonicalWaitId(entry.data.request_id)) return false
  if (scope === 'release') {
    const fields = ['request_id', 'expected_version', 'expected_released_at',
      ...(entry.path.endsWith('/mark') ? ['reason'] : entry.path.endsWith('/verify') ? ['evidence', 'task_finished', 'gpu_free'] : [])]
    if (Object.keys(entry.data).some((key) => !fields.includes(key))) return false
    return /^release-verifications\/[1-9][0-9]*\/(?:mark|verify|proxy)$/.test(entry.path)
      && Number.isSafeInteger(entry.data.expected_version) && entry.data.expected_version >= 0
      && (entry.data.expected_released_at === null || isTimestamp(entry.data.expected_released_at))
      && (entry.path.endsWith('/mark') ? isNonemptyText(faultDescription(entry.data.reason))
        : entry.path.endsWith('/verify') ? isNonemptyText(faultDescription(entry.data.evidence))
          && typeof entry.data.task_finished === 'boolean' && typeof entry.data.gpu_free === 'boolean' : true)
  }
  if (scope === 'fault') {
    if (entry.path === 'faults') return isPositiveId(entry.data.device_id) && isNonemptyText(faultDescription(entry.data.reason))
      && Object.keys(entry.data).every((key) => ['request_id', 'device_id', 'reason'].includes(key))
    return /^faults\/[1-9][0-9]*\/repair$/.test(entry.path) && isNonemptyText(faultDescription(entry.data.repair_result))
      && Object.keys(entry.data).every((key) => ['request_id', 'repair_result'].includes(key))
  }
  if (!/^(?:plans|plans\/[1-9][0-9]*\/(?:versions|activate))$/.test(entry.path)) return false
  const data = entry.data, activate = entry.path.endsWith('/activate'), version = entry.path.endsWith('/versions')
  const fields = activate ? ['request_id', 'expected_version']
    : ['request_id', 'device_id', 'start_at', 'end_at', 'reason', 'adjustments', ...(version ? ['expected_version'] : [])]
  if (Object.keys(data).some((key) => !fields.includes(key))
    || (activate || version) && !isPositiveId(data.expected_version)) return false
  return activate || isPositiveId(data.device_id) && typeof data.start_at === 'string' && typeof data.end_at === 'string'
    && typeof data.reason === 'string' && Array.isArray(data.adjustments) && data.adjustments.every((row) => !!row
      && !Array.isArray(row) && isPositiveId(row.reservation_id)
      && Object.keys(row).every((key) => ['reservation_id', 'device_id', 'start_at', 'end_at', 'min_memory_gb'].includes(key))
      && (row.device_id === undefined || isPositiveId(row.device_id)) && typeof row.start_at === 'string' && typeof row.end_at === 'string'
      && (row.min_memory_gb === undefined || typeof row.min_memory_gb === 'string'))
}
export function readMaintenanceWrites(accountId, scope = 'maintenance') {
  const entries = []
  let warning = ''
  try {
    for (let index = 0; index < localStorage.length; index++) {
      const key = localStorage.key(index)
      if (!key?.startsWith(maintenanceWritePrefix(accountId, scope))) continue
      try {
        const entry = JSON.parse(localStorage.getItem(key))
        if (isMaintenanceWrite(entry, accountId, scope) && key === maintenanceWritePrefix(accountId, scope) + entry.data.request_id) entries.push(entry)
        else warning = '原维护请求记录已损坏，内容已保留；核对存储前不能发起新写入。'
      } catch { warning = '无法完整读取原维护请求，记录已保留；核对存储前不能发起新写入。' }
    }
  } catch { warning = '无法读取浏览器原维护请求，核对存储前不能发起新写入。' }
  return { entries, warning }
}
export function retainMaintenanceWrite(accountId, value, scope = 'maintenance') {
  const entry = { account_id: accountId, path: value.path, data: value.data }
  try {
    if (!isMaintenanceWrite(entry, accountId, scope)) throw new Error('Invalid receipt')
    const key = maintenanceWritePrefix(accountId, scope) + entry.data.request_id, json = JSON.stringify(entry)
    const previous = localStorage.getItem(key)
    if (previous !== null && previous !== json) throw new Error('Existing request differs')
    localStorage.setItem(key, json)
    if (localStorage.getItem(key) !== json) throw new Error('Unverified storage')
  } catch { throw new ApiError('MAINTENANCE_STORAGE_UNAVAILABLE', '无法安全保存原维护请求，尚未发送。请检查浏览器存储后重试。') }
  return entry
}
export function clearMaintenanceWrite(accountId, entry, scope = 'maintenance') {
  try {
    const key = maintenanceWritePrefix(accountId, scope) + entry.data.request_id
    localStorage.removeItem(key)
    if (localStorage.getItem(key) !== null) throw new Error('Receipt was not removed')
  }
  catch { throw new ApiError('MAINTENANCE_STORAGE_UNAVAILABLE', '结果已核对，但原维护请求暂不能从浏览器移除；请保留原编号继续核对。') }
}

function isProxyRelease(row) {
  return !!row && ['id', 'usage_id', 'verification_id', 'original_user_id', 'actor_id'].every((key) => isPositiveId(row[key]))
    && isNonemptyText(row.evidence) && isTimestamp(row.released_at)
}
function isReleaseVerification(row) {
  return !!row && ['id', 'usage_id', 'device_id', 'version', 'marked_by_id'].every((key) => isPositiveId(row[key]))
    && ['EXPLICIT_MARK', 'LEGACY_ADOPTED'].includes(row.origin) && isTimestamp(row.obstruction_from_at)
    && timestampMicroseconds(row.obstruction_from_at) <= timestampMicroseconds(row.marked_at)
    && (row.origin !== 'EXPLICIT_MARK' || row.obstruction_from_at === row.marked_at)
    && isTimestamp(row.marked_at) && isNonemptyText(row.reason) && Array.isArray(row.reservation_ids)
    && row.reservation_ids.every(isPositiveId) && new Set(row.reservation_ids).size === row.reservation_ids.length
    && (row.original_released_at === null || isTimestamp(row.original_released_at))
    && (row.completed_at === null ? row.verified_by_id === null && row.task_finished === null && row.gpu_free === null && row.evidence === ''
      : isTimestamp(row.completed_at) && timestampMicroseconds(row.completed_at) >= timestampMicroseconds(row.marked_at)
        && isPositiveId(row.verified_by_id) && isNonemptyText(row.evidence)
        && typeof row.task_finished === 'boolean' && typeof row.gpu_free === 'boolean')
    && row.qualified === (row.completed_at !== null && row.task_finished && row.gpu_free)
}
function isReleaseCase(row) {
  return !!row && isUseRecord(row.usage) && isPositiveId(row.owner_id) && Number.isSafeInteger(row.version) && row.version >= 0
    && typeof row.pending === 'boolean' && row.pending === row.usage.release_pending_verification
    && (row.usage.release_verified_at === null || isTimestamp(row.usage.release_verified_at)) && isContact(row.contact) && (row.contact === null || row.contact.user_id === row.owner_id)
    && Array.isArray(row.history) && row.history.every((item, i) => isReleaseVerification(item)
      && item.usage_id === row.usage.id && item.device_id === row.usage.device_id && item.version <= row.version
      && (i === 0 || item.version > row.history[i - 1].version))
    && (row.history.length ? (row.verification?.qualified
      ? !row.pending && row.usage.release_verified_at === row.verification.completed_at
      : row.pending && row.usage.release_verified_at === null)
      : !row.pending || row.usage.release_verified_at === null)
    && (row.history.length ? JSON.stringify(row.verification) === JSON.stringify(row.history.at(-1)) : row.verification === null)
    && (row.proxy_release === null || isProxyRelease(row.proxy_release) && row.proxy_release.usage_id === row.usage.id
      && row.proxy_release.original_user_id === row.owner_id && row.proxy_release.released_at === row.usage.released_at
      && row.history.some((item) => item.id === row.proxy_release.verification_id && item.qualified && item.evidence === row.proxy_release.evidence))
}
const RELEASE_BUSINESS_CODES = ['STALE_VERIFICATION', 'VERIFICATION_REQUIRED', 'VERIFICATION_NOT_QUALIFIED', 'VERIFICATION_ALREADY_PENDING', 'USE_NOT_ACTIVE']
const RELEASE_ERROR_STATUS = { ...MAINTENANCE_ERROR_STATUS, USE_NOT_FOUND: 404, VERIFICATION_REQUEST_NOT_FOUND: 404,
  VERIFICATION_CLOCK_UNCERTAIN: 503, ...Object.fromEntries(RELEASE_BUSINESS_CODES.map((code) => [code, 409])) }
function isReleaseReply(reply, path, data, status, accountId) {
  const match = path.match(/^release-verifications\/([1-9][0-9]*)\/(mark|verify|proxy)$/)
  if (!match || !reply || reply.request_id !== data.request_id || !isNonemptyText(reply.message)
    || !isTimestamp(reply.decided_at) || !isReleaseCase(reply.case) || reply.case.usage.id !== Number(match[1])
    || reply.device_id !== reply.case.usage.device_id || typeof reply.can_handoff !== 'boolean') return false
  if (reply.can_handoff && (reply.case.pending || reply.case.usage.released_at === null)) return false
  if (status === 409) return RELEASE_BUSINESS_CODES.includes(reply.code)
  if (status !== 200) return false
  const row = reply.case, verification = row.verification
  if (match[2] === 'mark') return reply.code === 'RELEASE_MARKED' && row.pending && row.version === data.expected_version + 1
    && verification?.marked_by_id === accountId && verification?.reason === faultDescription(data.reason) && verification.completed_at === null
    && verification.marked_at === reply.decided_at && verification.original_released_at === data.expected_released_at
    && row.usage.released_at === data.expected_released_at
  if (match[2] === 'verify') return reply.code === 'RELEASE_VERIFIED' && row.version === data.expected_version + 1
    && verification?.verified_by_id === accountId && verification?.evidence === faultDescription(data.evidence) && verification.task_finished === data.task_finished
    && verification.gpu_free === data.gpu_free && verification.completed_at === reply.decided_at
    && row.usage.release_verified_at === (data.task_finished && data.gpu_free ? reply.decided_at : null)
    && row.pending === !(data.task_finished && data.gpu_free) && row.usage.released_at === data.expected_released_at
  if (row.pending || !verification?.qualified || row.usage.release_verified_at !== verification.completed_at) return false
  return reply.code === 'PROXY_RELEASED' ? row.version === data.expected_version + 1
    && isProxyRelease(row.proxy_release) && row.proxy_release.actor_id === accountId && row.proxy_release.verification_id === verification.id
    && row.proxy_release.released_at === reply.decided_at && data.expected_released_at === null
    : reply.code === 'RELEASE_ALREADY_RECORDED' && row.version === data.expected_version
      && data.expected_released_at !== null && row.usage.released_at === data.expected_released_at
}
export async function releaseVerificationRequest(path, { deviceSession, accountId, data, signal } = {}) {
  if (data !== undefined && !isMaintenanceWrite({ account_id: accountId, path, data }, accountId, 'release')) {
    throw new ApiError('MAINTENANCE_STORAGE_UNAVAILABLE', '原核实请求记录已损坏，内容已保留；核对存储前不能发送。')
  }
  const headers = { 'X-Device-Session': deviceSession, 'X-Application-Account': String(accountId) }
  if (data !== undefined) {
    const csrf = await request('auth/csrf', { signal, expectedStatus: 200 })
    signal?.throwIfAborted()
    if (typeof csrf?.csrf_token !== 'string' || !/^[0-9A-Za-z]{64}$/.test(csrf.csrf_token)) throw new ApiError('RESPONSE_UNREADABLE', '核实令牌读取失败')
    headers['X-CSRFToken'] = csrf.csrf_token; headers['Content-Type'] = 'application/json'
  }
  let reply
  try {
    reply = await request(`maintenance/${path}`, { method: data === undefined ? 'GET' : 'POST', headers, signal,
      expectedStatus: 200, ...(data === undefined ? {} : { body: JSON.stringify(data) }) })
  } catch (failure) {
    let known = false
    try {
      known = !!failure.payload && RELEASE_ERROR_STATUS[failure.payload.code] === failure.status
        && isNonemptyText(failure.payload.message) && (RELEASE_BUSINESS_CODES.includes(failure.payload.code)
          ? isReleaseReply(failure.payload, path, data, 409, accountId) : failure.payload.request_id === undefined || failure.payload.request_id === data?.request_id)
    } catch { /* An unreadable response preserves the original UUID. */ }
    if (!failure.status || known) throw failure
    throw new ApiError('RESPONSE_UNREADABLE', '核实结果尚未核对，请保留原编号')
  }
  let valid = false
  try {
    valid = data === undefined ? Array.isArray(reply?.uses) && reply.uses.every(isReleaseCase)
      && new Set(reply.uses.map((row) => row.usage.id)).size === reply.uses.length : isReleaseReply(reply, path, data, 200, accountId)
  } catch { /* Invalid rows remain unconfirmed. */ }
  if (!valid) throw new ApiError('RESPONSE_UNREADABLE', '核实结果尚未核对，请保留原编号')
  return reply
}
