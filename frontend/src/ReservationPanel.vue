<script setup>
import SystemIcon from './SystemIcon.vue'
import { computed, nextTick, onMounted, onUnmounted, ref, watch } from 'vue'
import ManagementTable from './ManagementTable.vue'
import { useRecordWorkspace } from './useRecordWorkspace.js'
import {
  beijingStart, cancelReservation, changeReservation, isTerminalReservationChange, listReservations,
  reservationChangeFieldErrors, startReservation, timestampMicroseconds,
} from './api.js'

const props = defineProps({
  accountId: { type: Number, required: true },
  revision: { type: Number, required: true },
  sessionPending: Boolean,
  notificationTarget: Object,
})
const emit = defineEmits(['session-changed', 'usage-changed'])
const reservations = ref([])
const selectedRecordId=ref(null)
const workspaceRoot=ref(null)
const reservationColumns=[{key:'device',label:'设备 / 服务器'},{key:'period',label:'预约时段（北京时间）'},{key:'status',label:'状态'}]
const reservationRows=computed(()=>reservations.value.map(item=>({id:item.id,device:item.gpu_identifier+'\n'+item.server,period:formatPeriod(item),status:reservationStatus(item)})))
const recordBusy=computed(()=>submitting.value||!!draft.value||!!cancellation.value||!!starting.value)
useRecordWorkspace(workspaceRoot,selectedRecordId,()=>!recordBusy.value,()=>{selectedRecordId.value=null})
const devices = ref([])
const loaded = ref(false)
const loading = ref(false)
const submitting = ref(false)
const panelHeading = ref(null)
const cancellationHeading = ref(null)
const startHeading = ref(null)
const draft = ref(null)
const starting = ref(null)
const estimate = ref('')
const startError = ref('')
const startErrorDetails = ref([])
const startReviewId = ref(null)
const cancellation = ref(null)
const cancellationReviewId = ref(null)
const cancellationError = ref('')
const refreshRequired = ref(false)
const identityUnverified = ref(false)
const mergeConflicts = ref([])
const listError = ref('')
const submitError = ref('')
const notice = ref('')
const conflicts = ref([])
const fieldErrors = ref({})
const lifetime = new AbortController()
let requestedRevision = props.revision
let successfulReadRevision = -1
let handledNotification = null
let cancellationTrigger = null
let startReviewUntil = 0
let startReviewObservedPending = false
let startProcessingMs = 0
let serverTime = 0
let serverTimeReadAt = 0
let refreshTimer
const edited = computed(() => reservations.value.find((item) => item.id === draft.value?.id))
const sessionHidden = computed(() => props.sessionPending || identityUnverified.value)
const fieldLabels = {
  device_id: '目标 GPU',
  start_at: '开始时间（北京时间）',
  duration_minutes: '时长（分钟）',
  min_memory_gb: '最低总显存（GB）',
}
const timeFormat = new Intl.DateTimeFormat('zh-CN', {
  timeZone: 'Asia/Shanghai', year: 'numeric', month: '2-digit', day: '2-digit',
  hour: '2-digit', minute: '2-digit', second: '2-digit', hourCycle: 'h23',
})

function formatPeriod(period) {
  return `${timeFormat.format(new Date(period.start_at))} – ${timeFormat.format(new Date(period.end_at))}`
}

function reservationStatus(reservation) {
  if (reservation.start_pending) return '登记处理中'
  if (reservation.usage?.status === 'RELEASED') return '已结束'
  if (reservation.fault) return '受影响'
  if (reservation.status === 'CONFIRMED' && reservation.start_blockers?.length) {
    return reservation.start_blockers.some((reason) => reason.code === 'FAULT') ? '受影响' : '交接受阻'
  }
  return {
    CONFIRMED: '已确认', STARTED: '使用中', EXPIRED: '逾期',
    UNABLE_TO_START: '未能开始', CANCELLED: '已取消',
  }[reservation.status] ?? '已结案'
}

function clearFeedback() {
  submitError.value = ''
  notice.value = ''
  conflicts.value = []
  fieldErrors.value = {}
}

async function checkIdentity(failure) {
  if (!['AUTH_REQUIRED', 'SESSION_EXPIRED', 'SESSION_CHANGED', 'FORBIDDEN', 'CSRF_FAILED'].includes(failure.code)) return
  identityUnverified.value = true
  await nextTick()
  if (lifetime.signal.aborted) return
  emit('session-changed', (accountId) => {
    if (!lifetime.signal.aborted && accountId === props.accountId) identityUnverified.value = false
  })
}

async function refresh() {
  if (loading.value || submitting.value || sessionHidden.value) return
  requestedRevision = props.revision
  const responseRevision = props.revision
  loading.value = true
  listError.value = ''
  try {
    const data = await listReservations(props.accountId, lifetime.signal)
    if (lifetime.signal.aborted) return
    const confirmedIds = new Set(reservations.value.filter((item) => item.status === 'CONFIRMED').map((item) => item.id))
    reservations.value = data.reservations
    successfulReadRevision = responseRevision
    if (reservations.value.some((item) => item.status === 'STARTED' && confirmedIds.has(item.id))) {
      emit('usage-changed')
    }
    devices.value = data.devices
    serverTime = Date.parse(data.server_time)
    serverTimeReadAt = performance.now()
    startProcessingMs = data.start_processing_seconds * 1000
    loaded.value = true
    if (startReviewId.value !== null) {
      const current = reservations.value.find((item) => item.id === startReviewId.value)
      if (current?.start_pending) {
        startReviewObservedPending = true
        startError.value = ''
      } else if (current?.status !== 'CONFIRMED' || startReviewObservedPending
        || performance.now() >= startReviewUntil) {
        startReviewId.value = null
        startReviewObservedPending = false
        startError.value = ''
        notice.value ||= current?.status === 'STARTED'
          ? `已登记开始 · 预约 #${current.id}`
          : '已刷新预约，请核对当前记录'
      }
    }
    if (starting.value) {
      const current = reservations.value.find((item) => item.id === starting.value.id)
      if (!current?.can_start || current.version !== starting.value.version) starting.value = null
    }
    if (cancellationReviewId.value !== null) {
      const current = reservations.value.find((item) => item.id === cancellationReviewId.value)
      cancellationReviewId.value = null
      cancellationError.value = ''
      notice.value = current?.status === 'CANCELLED'
        ? `预约已取消 · 预约 #${current.id}`
        : '已刷新预约，请核对当前记录'
    }
    if (cancellation.value) {
      const current = reservations.value.find((item) => item.id === cancellation.value.id)
      if (!current?.can_cancel || current.version !== cancellation.value.version) {
        cancellation.value = null
        notice.value = '预约已刷新，请核对当前记录'
        restoreCancellationFocus()
      }
    }
    if (draft.value && !edited.value?.can_edit) {
      refreshRequired.value = false
      notice.value = ''
      submitError.value ||= '当前预约无法修改，已保留填写内容'
    } else if (draft.value && (refreshRequired.value || edited.value.version !== draft.value.version)) {
      syncDraft(edited.value)
      refreshRequired.value = false
      clearFeedback()
      notice.value = mergeConflicts.value.length
        ? '已刷新预约，请为每个冲突字段选择要使用的值'
        : '已刷新预约，请核对当前记录和保留的修改内容'
    }
  } catch (failure) {
    if (lifetime.signal.aborted) return
    listError.value = failure.message
    await checkIdentity(failure)
  } finally {
    loading.value = false
  }
}

function reservationFields(reservation) {
  const local = new Date(Date.parse(reservation.start_at) + 8 * 60 * 60 * 1000).toISOString().slice(0, -1)
    .replace(/\.(\d*?)0+$/, '.$1').replace(/\.$/, '').replace(/(:\d\d):00$/, '$1')
  const duration = timestampMicroseconds(reservation.end_at) - timestampMicroseconds(reservation.start_at)
  return {
    device_id: reservation.device_id,
    start_at: local,
    duration_minutes: duration % 60_000_000n === 0n ? String(duration / 60_000_000n) : '',
  }
}

function syncDraft(reservation) {
  const form = draft.value
  const current = reservationFields(reservation)
  const pending = []
  for (const field of Object.keys(current)) {
    const unresolved = mergeConflicts.value.find((conflict) => conflict.field === field)
    const base = unresolved?.base ?? comparableValue(field, form.original[field], form.originalStart)
    const saved = comparableValue(field, current[field], reservation.start_at)
    const mine = comparableValue(field, form[field], form.exactStart)
    if (mine === base || mine === saved) {
      form[field] = current[field]
      if (field === 'start_at') form.exactStart = reservation.start_at
    } else if (saved !== base) {
      pending.push({
        field,
        base,
        current: current[field],
        mine: form[field],
        currentStart: field === 'start_at' ? reservation.start_at : null,
        mineStart: field === 'start_at' ? form.exactStart : null,
      })
    }
  }
  if (reservation.min_memory_gb !== null && form.min_memory_gb !== '') {
    const sameMinimum = comparableValue('min_memory_gb', form.min_memory_gb)
      === comparableValue('min_memory_gb', reservation.min_memory_gb)
    if (sameMinimum) form.min_memory_gb = ''
    else pending.push({ field: 'min_memory_gb', current: reservation.min_memory_gb, mine: form.min_memory_gb })
  }
  mergeConflicts.value = pending
  form.original = current
  form.originalStart = reservation.start_at
  form.version = reservation.version
}

function comparableValue(field, value, exactStart) {
  if (field === 'start_at') return timestampMicroseconds(exactStart ?? beijingStart(value)) ?? value
  if (field === 'duration_minutes' && /^\+?\d+$/.test(value)) return value.replace(/^\+?0*/, '') || '0'
  if (field === 'min_memory_gb' && /^\+?(?:\d+(?:\.\d*)?|\.\d+)$/.test(value)) {
    const [whole, fraction = ''] = value.replace(/^\+/, '').split('.')
    return `${whole.replace(/^0+/, '') || '0'}.${fraction.replace(/0+$/, '')}`
  }
  return value
}

function hasConflict(field) {
  return mergeConflicts.value.some((conflict) => conflict.field === field)
}

function displayConflictValue(field, value, exactStart) {
  if (field === 'device_id') {
    const device = devices.value.find((item) => item.id === value)
    return device ? `${device.server} · ${device.gpu_identifier}` : `GPU #${value}`
  }
  if (field === 'start_at' && exactStart) {
    const fraction = /\.(\d+)/.exec(exactStart)?.[1].replace(/0+$/, '')
    if (fraction) {
      const seconds = value.length === 16 ? `${value}:00` : value.slice(0, 19)
      return `${seconds}.${fraction}`
    }
  }
  return value || '未填写'
}

function resolveConflict(conflict, useCurrent) {
  draft.value[conflict.field] = conflict.field === 'min_memory_gb' ? '' : (useCurrent ? conflict.current : conflict.mine)
  if (conflict.field === 'start_at') {
    draft.value.exactStart = useCurrent ? conflict.currentStart : conflict.mineStart
  }
  mergeConflicts.value = mergeConflicts.value.filter(({ field }) => field !== conflict.field)
  if (!mergeConflicts.value.length) notice.value = '已选定冲突字段，请核对修改内容后提交'
}

function editStart(event) {
  const form = draft.value
  form.exactStart = event.target.value === form.original.start_at ? form.originalStart : null
}

function open(reservation) {
  if (draft.value || cancellation.value || starting.value || cancellationReviewId.value === reservation.id
    || startReviewId.value === reservation.id) return
  const original = reservationFields(reservation)
  draft.value = {
    ...original,
    id: reservation.id,
    version: reservation.version,
    original,
    originalStart: reservation.start_at,
    exactStart: reservation.start_at,
    min_memory_gb: '',
  }
  refreshRequired.value = false
  clearFeedback()
}

function openCancellation(reservation, event) {
  if (draft.value || cancellation.value || starting.value || cancellationReviewId.value !== null
    || loading.value || submitting.value || sessionHidden.value || !reservation.can_cancel) return
  clearFeedback()
  cancellationError.value = ''
  cancellationTrigger = event.currentTarget
  cancellation.value = reservation
  void nextTick(() => cancellationHeading.value?.focus())
}

function openStart(reservation) {
  if (draft.value || cancellation.value || starting.value || cancellationReviewId.value === reservation.id
    || startReviewId.value === reservation.id || loading.value || submitting.value
    || sessionHidden.value || !reservation.can_start || reservation.start_pending) return
  clearFeedback()
  startError.value = ''
  startErrorDetails.value = []
  cancellationError.value = ''
  starting.value = reservation
  estimate.value = ''
  void nextTick(() => startHeading.value?.focus())
}

async function submitStart() {
  const reservation = starting.value
  if (!reservation || loading.value || submitting.value || sessionHidden.value) return
  startError.value = ''
  startErrorDetails.value = []
  submitting.value = true
  let refreshNeeded = false
  try {
    const result = await startReservation(props.accountId, reservation, estimate.value, lifetime.signal)
    if (lifetime.signal.aborted) return
    starting.value = null
    if (result.code === 'RESERVATION_START_PENDING') {
      startReviewId.value = reservation.id
      startReviewUntil = performance.now() + startProcessingMs
      startReviewObservedPending = true
      reservations.value = reservations.value.map((item) => item.id === reservation.id
        ? { ...item, can_start: false, start_pending: true }
        : item)
      return
    }
    reservations.value = reservations.value.map((item) => item.id === reservation.id
      ? { ...result.reservation, usage: result.usage }
      : item)
    notice.value = `${result.message} · 预约 #${reservation.id}`
    emit('usage-changed')
  } catch (failure) {
    if (lifetime.signal.aborted) return
    startError.value = failure.message
    startErrorDetails.value = failure.code === 'RESERVATION_START_REJECTED'
      ? (failure.payload?.blockers ?? []).map((reason) => reason.message) : []
    if (failure.code === 'RESERVATION_START_UNCONFIRMED') {
      startReviewId.value = reservation.id
      startReviewUntil = performance.now() + startProcessingMs
      startReviewObservedPending = false
      starting.value = null
    } else if (failure.status === 409 && failure.code !== 'SESSION_CHANGED') {
      starting.value = null
      refreshNeeded = true
    }
    await checkIdentity(failure)
  } finally {
    submitting.value = false
    if (!starting.value) await nextTick(() => {
      if (!sessionHidden.value) panelHeading.value?.focus()
    })
  }
  if (refreshNeeded) await refresh()
}

function restoreCancellationFocus() {
  const trigger = cancellationTrigger
  cancellationTrigger = null
  void nextTick(() => {
    if (sessionHidden.value || lifetime.signal.aborted) return
    if (trigger?.isConnected && !trigger.disabled) trigger.focus()
    else panelHeading.value?.focus()
  })
}

function closeCancellation() {
  cancellation.value = null
  cancellationError.value = ''
  restoreCancellationFocus()
}

async function submitCancellation() {
  const confirmed = cancellation.value
  if (!confirmed || loading.value || submitting.value || sessionHidden.value) return
  cancellationError.value = ''
  submitting.value = true
  let cancelled = false
  try {
    const result = await cancelReservation(props.accountId, confirmed, lifetime.signal)
    if (lifetime.signal.aborted) return
    reservations.value = reservations.value.map((item) => item.id === confirmed.id ? result.reservation : item)
      .sort(compareReservations)
    cancellation.value = null
    notice.value = `${result.message} · 预约 #${confirmed.id}`
    cancelled = true
  } catch (failure) {
    if (lifetime.signal.aborted) return
    cancellationError.value = failure.message
    if (['STALE_RESERVATION', 'RESERVATION_CANCEL_UNCONFIRMED', 'RESERVATION_NOT_FOUND'].includes(failure.code)) {
      cancellationReviewId.value = confirmed.id
      cancellation.value = null
    }
    if (['RESERVATION_ALREADY_STARTED', 'RESERVATION_NOT_CANCELLABLE', 'RESERVATION_EXPIRED'].includes(failure.code)) {
      cancellation.value = null
      reservations.value = reservations.value.map((item) => item.id === confirmed.id
        ? { ...item, can_cancel: false, can_edit: false }
        : item)
    }
    await checkIdentity(failure)
  } finally {
    submitting.value = false
    if (!cancellation.value) restoreCancellationFocus()
  }
  if (cancelled) await refresh()
}

function close() {
  draft.value = null
  mergeConflicts.value = []
  refreshRequired.value = false
  clearFeedback()
}

function compareReservations(a, b) {
  const startA = timestampMicroseconds(a.start_at)
  const startB = timestampMicroseconds(b.start_at)
  return startA === startB ? a.id - b.id : (startA < startB ? -1 : 1)
}

async function submit() {
  if (!edited.value?.can_edit || refreshRequired.value || mergeConflicts.value.length
    || loading.value || submitting.value || sessionHidden.value) return
  const form = draft.value
  const data = {
    device_id: form.device_id,
    version: form.version,
    start_at: form.exactStart ?? beijingStart(form.start_at),
    duration_minutes: form.duration_minutes,
  }
  if (edited.value.min_memory_gb === null) data.min_memory_gb = form.min_memory_gb
  clearFeedback()
  submitting.value = true
  try {
    const result = await changeReservation(props.accountId, form.id, data, lifetime.signal)
    if (lifetime.signal.aborted) return
    reservations.value = reservations.value.map((item) => item.id === form.id ? result.reservation : item)
      .sort(compareReservations)
    draft.value = null
    notice.value = `${result.message} · 预约 #${form.id}`
  } catch (failure) {
    if (lifetime.signal.aborted) return
    submitError.value = failure.message
    fieldErrors.value = reservationChangeFieldErrors(failure)
    const reason = failure.code === 'RESERVATION_CHANGE_REJECTED' ? failure.payload.reason_code : null
    conflicts.value = reason ? failure.payload.conflicts : []
    if (isTerminalReservationChange(reason)) {
      reservations.value = reservations.value.map((item) => item.id === form.id
        ? { ...item, can_edit: false, can_cancel: reason === 'RESERVATION_STARTED_PERIOD' && item.can_cancel }
        : item)
    }
    refreshRequired.value = reason === 'STALE_RESERVATION'
      || failure.code === 'RESERVATION_CHANGE_UNCONFIRMED' || failure.code === 'RESERVATION_NOT_FOUND'
    await checkIdentity(failure)
  } finally {
    submitting.value = false
  }
}

function refreshStartStatus() {
  if (document.hidden || !loaded.value || draft.value || cancellation.value || starting.value) return
  const nearStart = serverTime + performance.now() - serverTimeReadAt + 60_000
  if (startReviewId.value !== null || reservations.value.some((record) =>
    record.status === 'CONFIRMED' && Date.parse(record.start_at) <= nearStart)) void refresh()
}

onMounted(() => {
  void refresh()
  refreshTimer = window.setInterval(refreshStartStatus, 5000)
  document.addEventListener('visibilitychange', refreshStartStatus)
})
watch([() => props.notificationTarget, reservations, loading, submitting, sessionHidden,recordBusy], async () => {
  const target = props.notificationTarget
  if (!target || target.type !== 'reservation' || target.nonce === handledNotification
    || sessionHidden.value || loading.value || recordBusy.value || successfulReadRevision !== props.revision) return
  if (!reservations.value.some((item) => item.id === target.id)) return
  handledNotification = target.nonce
  selectedRecordId.value=target.id
  await nextTick()
  const record = document.getElementById(`reservation-record-${target.id}`)
  record?.scrollIntoView({ block: 'center' })
  record?.focus({ preventScroll: true })
}, { flush: 'post' })

watch([() => props.revision, loading, submitting, sessionHidden], () => {
  if (props.revision !== requestedRevision || (!loaded.value && !listError.value)) void refresh()
})
onUnmounted(() => {
  lifetime.abort()
  window.clearInterval(refreshTimer)
  document.removeEventListener('visibilitychange', refreshStartStatus)
})
</script>

<template>
  <section ref="workspaceRoot" v-show="!sessionHidden" class="reservation-panel" aria-labelledby="reservation-title">
    <h2 id="reservation-title" ref="panelHeading" tabindex="-1">我的预约</h2>
    <button v-show="selectedRecordId===null" type="button" class="reservation-refresh" :disabled="loading || submitting" @click="refresh">
      刷新预约
    </button>
    <p v-if="loading" role="status">正在读取预约…</p>
    <p v-if="listError" class="error" role="alert">{{ listError }}</p>
    <ManagementTable :inert="selectedRecordId!==null" name="预约记录" noun="预约" :rows="reservationRows" :columns="reservationColumns" :selected-id="selectedRecordId" :busy="loading" :selection-disabled="recordBusy" empty-text="暂无预约，请从设备查询与申请发起预约。" @select="selectedRecordId=$event" @filter-change="!recordBusy&&(selectedRecordId=null)" />
    <div v-show="selectedRecordId!==null" class="record-detail-workspace" aria-label="预约详情与办理" role="region">
    <header class="record-detail-title"><div><span>预约办理</span><h3>预约 #{{ selectedRecordId }}</h3></div><div class="record-detail-tools"><button type="button" class="button-secondary" :disabled="loading || submitting" @click="refresh">刷新预约</button><button class="button-secondary" :disabled="recordBusy" @click="selectedRecordId=null">关闭预约详情</button></div></header>
    <ul v-if="reservations.length" class="reservation-list">
      <li v-for="reservation in reservations" v-show="selectedRecordId===reservation.id" :id="`reservation-record-${reservation.id}`" :key="reservation.id" tabindex="-1">
        <header class="record-resource-summary"><span class="resource-gpu-icon"><SystemIcon name="chip" :size="27"/></span><div><strong>{{ reservation.server }} · {{ reservation.gpu_identifier }}</strong><small>预约记录 #{{ reservation.id }}</small></div><span class="record-state" :data-tone="reservation.status==='CONFIRMED'?'positive':'quiet'" :role="reservation.start_pending?'status':undefined">{{ reservationStatus(reservation) }}</span></header>
        <h4 class="record-section-heading">预约信息</h4>
        <dl class="record-facts"><div><dt>预约开始</dt><dd>{{ timeFormat.format(new Date(reservation.start_at)) }}<small>北京时间</small></dd></div><div><dt>预约结束</dt><dd>{{ timeFormat.format(new Date(reservation.end_at)) }}<small>北京时间</small></dd></div><div v-if="reservation.registration_deadline"><dt>登记截止</dt><dd>{{ timeFormat.format(new Date(reservation.registration_deadline)) }}</dd></div><div><dt>最低总显存</dt><dd>{{ reservation.min_memory_gb==null?'未指定':reservation.min_memory_gb+' GB' }}</dd></div></dl>
        <p v-if="reservation.fault" class="error">故障 #{{ reservation.fault.id }} · {{ reservation.fault.reason || '原因待确认' }}</p>
        <p v-if="reservation.cancelled_at">取消时间 {{ timeFormat.format(new Date(reservation.cancelled_at)) }}（北京时间）</p>
        <ul v-if="(reservation.start_blockers?.length || reservation.start_reasons?.length) && !reservation.usage">
          <li v-for="(reason, index) in (reservation.start_reasons?.length ? reservation.start_reasons : reservation.start_blockers)"
            :key="index">
            {{ reason.message }}
            <span v-if="'contact' in reason">
              · 联系 <template v-if="reason.contact?.name">{{ reason.contact.name }} · </template>{{ reason.contact?.value ?? '待确认' }}
            </span>
          </li>
        </ul>
        <template v-if="reservation.usage">
          <p>登记开始 {{ timeFormat.format(new Date(reservation.usage.start_at)) }}（北京时间）</p>
          <p>确认用卡至 {{ timeFormat.format(new Date(reservation.usage.end_at)) }}（北京时间）</p>
          <p v-if="reservation.usage.estimated_end_at">
            预计结束 {{ timeFormat.format(new Date(reservation.usage.estimated_end_at)) }}（北京时间）
            <span v-if="reservation.usage.estimate_updated_at">
              · 更新于 {{ timeFormat.format(new Date(reservation.usage.estimate_updated_at)) }}
            </span>
          </p>
          <p v-else>预计结束未填写</p>
        </template>
        <h4 v-if="reservation.can_edit || reservation.can_cancel || reservation.can_start" class="record-section-heading">办理此预约</h4>
        <div v-if="reservation.can_edit || reservation.can_cancel || reservation.can_start" class="reservation-actions">
          <button v-if="reservation.can_start && !reservation.start_pending" type="button"
            :disabled="submitting || loading || !!draft || !!cancellation || !!starting
              || startReviewId === reservation.id || cancellationReviewId === reservation.id"
            @click="openStart(reservation)">开始使用</button>
          <button v-if="reservation.can_edit" type="button" class="reservation-edit"
            :disabled="submitting || loading || !!draft || !!cancellation || !!starting
              || cancellationReviewId === reservation.id || startReviewId === reservation.id"
            @click="open(reservation)">
            修改预约
          </button>
          <button v-if="reservation.can_cancel" type="button" class="reservation-cancel"
            :disabled="submitting || loading || !!draft || !!cancellation || !!starting || cancellationReviewId !== null"
            @click="openCancellation(reservation, $event)">
            取消预约
          </button>
        </div>
      </li>
    </ul>
    <p v-if="notice" role="status">{{ notice }}</p>
    <p v-if="cancellationError" class="error" role="alert">{{ cancellationError }}</p>
    <div v-if="startError" class="error" role="alert">
      <p>{{ startError }}</p>
      <ul v-if="startErrorDetails.length">
        <li v-for="(detail, index) in startErrorDetails" :key="index">{{ detail }}</li>
      </ul>
    </div>

    <section v-if="starting" class="reservation-cancellation" aria-labelledby="reservation-start-title">
      <h3 id="reservation-start-title" ref="startHeading" tabindex="-1">登记开始 #{{ starting.id }}</h3>
      <p>{{ starting.server }} · {{ starting.gpu_identifier }}</p>
      <p>{{ formatPeriod(starting) }}（北京时间）</p>
      <form @submit.prevent="submitStart">
        <label for="registration-estimate">预计结束（可选，北京时间）</label>
        <input id="registration-estimate" v-model="estimate" type="datetime-local" :disabled="submitting || loading">
        <div class="reservation-actions">
          <button type="submit" :disabled="submitting || loading || sessionHidden">确认开始</button>
          <button type="button" class="close-button" :disabled="submitting || loading"
            @click="starting = null; panelHeading?.focus()">关闭登记</button>
        </div>
      </form>
      <p v-if="submitting" role="status">处理中…</p>
    </section>

    <section v-if="cancellation" class="reservation-cancellation" aria-labelledby="reservation-cancel-title">
      <h3 id="reservation-cancel-title" ref="cancellationHeading" tabindex="-1">取消预约 #{{ cancellation.id }}</h3>
      <p>{{ cancellation.server }} · {{ cancellation.gpu_identifier }}</p>
      <p>{{ formatPeriod(cancellation) }}（北京时间）</p>
      <form class="reservation-actions" @submit.prevent="submitCancellation">
        <button type="submit" :disabled="submitting || loading || sessionHidden">确认取消</button>
        <button type="button" class="close-button" :disabled="submitting || loading" @click="closeCancellation">
          关闭取消
        </button>
      </form>
      <p v-if="submitting" role="status">处理中…</p>
    </section>

    <section v-if="draft" class="reservation-change" aria-labelledby="reservation-change-title">
      <h3 id="reservation-change-title">修改预约 #{{ draft.id }}</h3>
      <form novalidate @submit.prevent="submit">
        <fieldset :disabled="submitting || loading || sessionHidden || !edited?.can_edit">
          <label for="reservation-device">目标 GPU</label>
          <select id="reservation-device" v-model="draft.device_id" :disabled="hasConflict('device_id')" required>
            <option v-for="device in devices" :key="device.id" :value="device.id">
              {{ device.server }} · {{ device.gpu_identifier }} · {{ device.memory_gb ?? '显存待补充' }}{{ device.memory_gb === null ? '' : ' GB' }}
            </option>
          </select>
          <p v-if="fieldErrors.device_id" class="error">{{ fieldErrors.device_id }}</p>

          <label for="reservation-start">开始时间（北京时间）</label>
          <input id="reservation-start" v-model="draft.start_at" type="datetime-local" step="any"
            :disabled="hasConflict('start_at')" required @input="editStart">
          <p v-if="fieldErrors.start_at" class="error">{{ fieldErrors.start_at }}</p>

          <label for="reservation-duration">时长（分钟）</label>
          <input id="reservation-duration" v-model="draft.duration_minutes" type="text" inputmode="numeric"
            :disabled="hasConflict('duration_minutes')" required>
          <p v-if="fieldErrors.duration_minutes" class="error">{{ fieldErrors.duration_minutes }}</p>

          <label for="reservation-memory">最低总显存（GB）</label>
          <input v-if="edited?.min_memory_gb != null" id="reservation-memory" :value="edited.min_memory_gb" readonly>
          <input v-else id="reservation-memory" v-model="draft.min_memory_gb" inputmode="decimal" required>
          <p v-if="fieldErrors.min_memory_gb" class="error">{{ fieldErrors.min_memory_gb }}</p>

        </fieldset>
        <fieldset v-for="conflict in mergeConflicts" :key="conflict.field" class="reservation-merge"
          :disabled="submitting || loading || sessionHidden || !edited?.can_edit">
          <legend>{{ fieldLabels[conflict.field] }}有冲突</legend>
          <p v-if="conflict.field === 'min_memory_gb'">
            我的输入 {{ conflict.mine }} GB。最低显存已登记，请确认沿用当前预约值。
          </p>
          <button type="button" @click="resolveConflict(conflict, true)">
            使用当前预约值 {{ displayConflictValue(conflict.field, conflict.current, conflict.currentStart) }}
          </button>
          <button v-if="conflict.field !== 'min_memory_gb'" type="button" @click="resolveConflict(conflict, false)">
            使用我的输入 {{ displayConflictValue(conflict.field, conflict.mine, conflict.mineStart) }}
          </button>
        </fieldset>
        <div class="reservation-actions">
          <button type="submit"
            :disabled="submitting || loading || sessionHidden || refreshRequired || !!mergeConflicts.length || !edited?.can_edit">提交修改</button>
          <button type="button" class="close-button" :disabled="submitting || loading" @click="close">关闭修改</button>
        </div>
      </form>
      <p v-if="submitting" role="status">处理中…</p>
      <p v-if="submitError" class="error" role="alert">{{ submitError }}</p>
      <ul v-if="conflicts.length" class="error" aria-label="重叠时段（北京时间）">
        <li v-for="(conflict, index) in conflicts" :key="index">
          {{ conflict.message }} · {{ formatPeriod(conflict.overlap) }}
        </li>
      </ul>
    </section>
    </div>
  </section>
</template>

<style scoped>
.reservation-panel {
  width: min(100%, 42rem);
  margin-top: 1.5rem;
  padding: clamp(1.35rem, 5vw, 2.5rem);
  border: 1px solid var(--line);
  border-radius: 1rem;
  background: var(--surface);
}

h2 { margin: 0; }

.reservation-refresh, .reservation-actions button {
  width: auto;
}

.reservation-refresh { margin-block: 0.75rem; }

.reservation-list {
  list-style: none;
  padding: 0;
}

.reservation-list > li, .reservation-change, .reservation-cancellation {
  margin-block: 0.75rem;
  padding: 1rem;
  border: 1px solid var(--line);
  border-radius: 0.45rem;
  overflow-wrap: anywhere;
}

.reservation-change, .reservation-cancellation { background: var(--surface-soft); }
.reservation-change h3, .reservation-cancellation h3 { margin: 0 0 0.8rem; }
.reservation-list p { margin: 0.25rem 0; }

fieldset {
  display: grid;
  gap: 0.4rem;
  margin: 0;
  padding: 0;
  border: 0;
  min-width: 0;
}

select {
  width: 100%;
  min-height: 2.85rem;
  margin-bottom: 0.75rem;
  padding: 0.55rem 0.7rem;
  border: 1px solid var(--control-border);
  border-radius: 0.45rem;
  background: var(--surface);
  color: inherit;
  font: inherit;
}

.reservation-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 0.5rem;
}

.reservation-merge {
  margin-bottom: 0.75rem;
}

.reservation-merge button { width: auto; justify-self: start; }

.close-button { border-color: var(--control-border); background: var(--surface); color: var(--text-main); }
.close-button:hover:not(:disabled) { background: var(--surface-soft); }
ul.error { padding-inline-start: 1.75rem; }
</style>
