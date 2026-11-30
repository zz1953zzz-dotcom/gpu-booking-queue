<script setup>
import { computed, nextTick, onBeforeUnmount, onMounted, reactive, ref, useId, watch } from 'vue'
import ManagementTable from './ManagementTable.vue'
import { acceptWaitResult, canonicalWaitId, clearWaitCache, confirmClaim, isWaitDuration, isWaitInput, joinWait, listWaits, queryClaimAllocation, queryWaitRequest, readClaimLookups, readWaitCache, cancelWait, queryWaitCancellation, readWaitCancelCache, acceptWaitCancelResult } from './api.js'

const props = defineProps({ accountId: { type: Number, required: true }, sessionPending: Boolean,
  compact: Boolean, target: Object })
const emit = defineEmits(['session-changed', 'settled', 'claimed'])
const durationId = useId()
const durationErrorId = `${durationId}-error`
const duration = ref(String(props.target?.duration_minutes ?? ''))
const maxDuration = ref(null)
const entries = ref([])
const waits = ref([])
const selectedRecordId=ref(null)
const waitColumns=[{key:'device',label:'设备 / 服务器'},{key:'sequence',label:'原顺序'},{key:'duration',label:'申请时长'},{key:'status',label:'状态'}]
const waitRows=computed(()=>listStatus.value==='verified'?waits.value.map(item=>({id:item.id,device:item.gpu_identifier+'\n'+item.server,sequence:item.sequence??'待确认',duration:(item.duration_minutes??'待确认')+' 分钟',status:labels[item.status]})):[])
const states = reactive({})
const warning = ref('')
const listError = ref('')
const listStatus = ref('unverified')
const claimDetail = ref(null)
const claimError = ref('')
const claimBusy = ref(false)
const claimResult = ref(null)
const claimUnknown = ref(false)
const claimSubmitting = ref(false)
const claimVerified = ref(false)
const claimLookups = ref([])
const claimLookupWarning = ref('')
const cancelTarget = ref(null)
const cancelEntries = ref([])
const cancelStates = reactive({})
const cancelWarning = ref('')
const cancelHeading = ref(null)
const refreshWaitControl = ref(null)
const cancelControls = new Map()
const cancelDisplayed = computed(() => [...cancelEntries.value, ...Object.values(cancelStates)
  .filter((state) => !cancelEntries.value.some((data) => data.request_id === state.data.request_id)).map((state) => state.data)])
const serverClock = ref(null)
let clockAnchor = null
let pollTimer
let tickTimer
let listInFlight = false
let listRefreshQueued = false
let claimRead = 0
let hasListSnapshot = false
const formError = ref('')
const fieldError = ref('')
const busy = ref(false)
const outcome = ref(null)
const attempt = ref(null)
const unknown = ref(false)
const verifying = ref(false)
const queued = new Map()
const verifiedTerminals = new Map()
let mounted = true
let epoch = 0
let listRun = 0
let controller = new AbortController()
const clock = new Intl.DateTimeFormat('zh-CN', { timeZone: 'Asia/Shanghai', dateStyle: 'medium', timeStyle: 'medium' })
const time = (value) => value ? clock.format(new Date(value)) : '待确认'
const labels = { WAITING: '等待中', READY: '待领取', PROCESSING: '领取处理中', AFFECTED: '受影响', CLAIMED: '已领取', CLOSED: '已结案', CANCELLED: '已取消' }
const occupied = computed(() => waits.value.some((record) => ['WAITING', 'READY', 'PROCESSING', 'AFFECTED'].includes(record.status)))
const claimWithinWindow = computed(() => {
  const detail = claimDetail.value
  const latest = waits.value.find((record) => record.allocation?.id === detail?.allocation.id)
  const checkedAt = Date.parse(serverClock.value)
  return listStatus.value === 'verified' && claimVerified.value && !claimBusy.value && !claimSubmitting.value
    && detail?.within_window === true
    && Number.isSafeInteger(detail.allocation.duration_minutes) && detail.allocation.duration_minutes > 0
    && detail.allocation.status === 'READY' && latest?.status === 'READY' && latest.allocation.status === 'READY'
    && checkedAt >= Date.parse(detail.allocation.visible_at) && checkedAt < Date.parse(detail.allocation.expires_at)
})
const displayed = computed(() => [...entries.value, ...Object.values(states).filter((state) => isWaitInput(state.data)
  && !entries.value.some((data) => data.request_id === state.data.request_id)).map((state) => state.data)])
function current(run) { return mounted && run === epoch && !props.sessionPending && !verifying.value }
function refreshCache(event) {
  if (event?.type === 'storage' && event.newValue === null && event.oldValue
    && event.key?.startsWith(`gpu:wait-request:${props.accountId}:`)) {
    try {
      const data = JSON.parse(event.oldValue)
      if (event.key === `gpu:wait-request:${props.accountId}:${data.request_id}`
        && isWaitInput(data)) queued.set(data.request_id, data)
    } catch { /* A damaged cross-tab message cannot settle a request. */ }
  }
  if (!mounted || props.sessionPending || verifying.value) return
  refreshClaimCache()
  refreshCancelCache()
  if (props.compact) { drain(); return }
  const cache = readWaitCache(props.accountId)
  entries.value = cache.entries
  warning.value = cache.warning
  drain()
}
function refreshClaimCache() {
  if (!mounted || props.compact || props.sessionPending || verifying.value) return
  const cache = readClaimLookups(props.accountId)
  claimLookups.value = cache.allocations
  claimLookupWarning.value = cache.warning
}
function refreshCancelCache() {
  if (!mounted || props.compact || props.sessionPending || verifying.value) return
  const cache = readWaitCancelCache(props.accountId)
  cancelEntries.value = cache.entries
  cancelWarning.value = cache.warning
}
function prepareCancel(record) {
  if (!current(epoch) || listStatus.value !== 'verified' || !['WAITING', 'AFFECTED', 'READY', 'PROCESSING'].includes(record.status)) return
  cancelTarget.value = JSON.parse(JSON.stringify({ wait_id: record.id, request_id: crypto.randomUUID(),
    expected_status: record.status, expected_allocation_id: record.allocation?.id ?? null, allocation: record.allocation ?? null }))
  void nextTick(() => cancelHeading.value?.focus())
}
function focusWaitControl(waitId) {
  void nextTick(() => (cancelControls.get(waitId) ?? refreshWaitControl.value)?.focus())
}
function keepWaiting() {
  if (!cancelTarget.value || cancelStates[cancelTarget.value.request_id]?.busy) return
  const waitId = cancelTarget.value.wait_id
  cancelTarget.value = null
  focusWaitControl(waitId)
}
function refreshSettledWaits() {
  // Withdraw every pre-decision snapshot. A read already in flight must finish
  // before its queued successor, and can never restore the settled old state.
  listRun++
  listStatus.value = 'unverified'
  hasListSnapshot = false
  waits.value = []
  claimVerified.value = false
  void refreshList()
}
async function performCancel(data, operation = 'retry') {
  if (!current(epoch) || cancelStates[data.request_id]?.busy) return
  const run = epoch
  cancelStates[data.request_id] = { data, busy: true, result: null, error: '' }
  const state = cancelStates[data.request_id]
  try {
    const result = operation === 'query' ? await queryWaitCancellation(props.accountId, data, controller.signal)
      : await cancelWait(props.accountId, data, controller.signal)
    if (!current(run)) return
    acceptWaitCancelResult(props.accountId, data, result)
    state.result = result
    if (cancelTarget.value?.request_id === data.request_id) cancelTarget.value = null
    refreshCancelCache()
    refreshSettledWaits()
    focusWaitControl(data.wait_id)
    emit('settled')
    if (result.allocation_result?.code === 'CLAIM_CONFIRMED') emit('claimed', result.allocation_result)
  } catch (failure) {
    if (!current(run) || identityError(failure)) return
    state.error = failure.code === 'WAIT_CANCEL_REQUEST_NOT_FOUND'
      ? '未找到原取消请求，结果仍未知；请保留原编号和目标同号重试。' : failure.message
  } finally { if (current(run)) state.busy = false }
}
function drain() {
  if (!current(epoch)) return
  for (const [id, data] of queued) {
    if (states[id]?.busy || props.compact && busy.value) continue
    queued.delete(id)
    void recover(data, 'query')
  }
}
function invalidateList() {
  listStatus.value = 'unverified'
  waits.value = []
  hasListSnapshot = false
  maxDuration.value = null
  clockAnchor = null
  serverClock.value = null
  claimDetail.value = null
  claimError.value = ''
  claimBusy.value = false
  claimResult.value = null
  claimUnknown.value = false
  claimSubmitting.value = false
  claimVerified.value = false
  claimLookups.value = []
  claimLookupWarning.value = ''
  claimRead++
  cancelTarget.value = null
  cancelEntries.value = []
  cancelWarning.value = ''
  for (const id of Object.keys(cancelStates)) delete cancelStates[id]
}
function checkIdentity() {
  invalidateList()
  verifying.value = true
  epoch++
  controller.abort()
  controller = new AbortController()
  emit('session-changed', (accountId) => {
    if (!mounted || accountId !== props.accountId) return
    verifying.value = false
    refreshCache()
    void refreshList()
  })
}
function identityError(failure) {
  if (!['AUTH_REQUIRED', 'SESSION_EXPIRED', 'SESSION_CHANGED', 'FORBIDDEN', 'CSRF_FAILED'].includes(failure.code)) return false
  checkIdentity()
  return true
}
function anchorServerClock(value, requestedAt) {
  const receivedAt = performance.now()
  const previous = clockAnchor ? clockAnchor.server + receivedAt - clockAnchor.local : 0
  // 全部往返耗时计入响应年龄，采用保守上界，慢旧快照不能延长窗口。
  const server = Math.max(previous, Date.parse(value) + receivedAt - requestedAt)
  clockAnchor = { server, local: receivedAt }
  serverClock.value = new Date(server).toISOString()
}
async function refreshList() {
  if (props.sessionPending || verifying.value) return
  if (listInFlight) { listRefreshQueued = true; return }
  listInFlight = true
  const run = epoch
  const read = ++listRun
  const requestedAt = performance.now()
  listError.value = ''
  if (listStatus.value !== 'verified') listStatus.value = 'loading'
  try {
    const reply = await listWaits(props.accountId, controller.signal)
    if (current(run) && read === listRun) {
      waits.value = reply.waits
      maxDuration.value = reply.application_max_duration_minutes
      hasListSnapshot = true
      listStatus.value = 'verified'
      anchorServerClock(reply.server_time, requestedAt)
      if (claimDetail.value?.processing && !claimBusy.value && !claimSubmitting.value) void inspectClaim(claimDetail.value.allocation)
    }
  } catch (failure) {
    if (!current(run) || read !== listRun) return
    listStatus.value = hasListSnapshot ? 'stale' : 'unverified'
    if (!identityError(failure)) listError.value = failure.message
  } finally {
    listInFlight = false
    if (mounted && !props.compact) {
      clearTimeout(pollTimer)
      if (listRefreshQueued) {
        listRefreshQueued = false
        void refreshList()
      } else pollTimer = setTimeout(poll, Math.max(0, 1000 - (performance.now() - requestedAt)))
    }
  }
}
async function inspectClaim(allocation) {
  if (claimBusy.value || claimSubmitting.value || !current(epoch) || listStatus.value !== 'verified') return
  const run = epoch
  const read = ++claimRead
  const requestedAt = performance.now()
  if (claimDetail.value?.allocation.id !== allocation.id) {
    claimDetail.value = { allocation, within_window: false, processing: false, result: null, message: '正在核对原分配' }
    claimResult.value = null
    claimUnknown.value = false
  }
  claimError.value = ''
  claimVerified.value = false
  claimBusy.value = true
  try {
    const reply = await queryClaimAllocation(props.accountId, allocation, controller.signal)
    if (current(run) && read === claimRead && listStatus.value === 'verified') {
      anchorServerClock(reply.server_time, requestedAt)
      claimDetail.value = reply
      claimVerified.value = true
      claimUnknown.value = false
      if (reply.result) acceptClaim(reply.result)
      else if (!reply.processing) claimResult.value = null
    }
  } catch (failure) {
    if (current(run) && read === claimRead && !identityError(failure)) claimError.value = failure.message
  } finally { if (current(run) && read === claimRead) claimBusy.value = false }
}
function acceptClaim(result) {
  const previous = claimResult.value
  claimResult.value = result
  claimUnknown.value = false
  if (result.code === 'CLAIM_CONFIRMED' && previous?.usage?.id !== result.usage.id) emit('claimed', result)
  if (['CLAIM_REJECTED', 'CLAIM_LEGACY_CLOSED'].includes(result.code)
    && (previous?.allocation_id !== result.allocation_id || previous?.decided_at !== result.decided_at
      || previous?.code !== result.code)) emit('settled')
}
async function claim() {
  if (claimBusy.value || claimSubmitting.value || !current(epoch) || !claimDetail.value) return
  const allocation = claimDetail.value.allocation
  if (!claimWithinWindow.value && !claimUnknown.value && !claimResult.value) return
  const run = epoch
  const read = ++claimRead
  claimSubmitting.value = true
  claimError.value = ''
  try {
    const result = await confirmClaim(props.accountId, allocation, controller.signal)
    if (!current(run) || read !== claimRead) return
    acceptClaim(result)
    if (result.code === 'CLAIM_PENDING') {
      claimDetail.value = { ...claimDetail.value, message: result.message, processing: true, within_window: false,
        allocation: { ...allocation, status: 'PROCESSING', received_at: result.received_at,
          processing_deadline: result.processing_deadline } }
    } else {
      claimDetail.value = { ...claimDetail.value, message: result.message, processing: false, within_window: false, result,
        allocation: { ...allocation, status: 'CLOSED', result, outcome: result.outcome } }
      void refreshList()
    }
  } catch (failure) {
    if (!current(run) || read !== claimRead || identityError(failure)) return
    if (failure.code === 'CLAIM_NOT_SAVED') { claimError.value = failure.message; return }
    claimUnknown.value = true
    claimError.value = failure.message
  } finally { if (current(run) && read === claimRead) claimSubmitting.value = false }
}
function poll() {
  if (!mounted) return
  void refreshList()
}
function settled(event) {
  const detail = event.detail
  if (!current(epoch) || detail?.accountId !== props.accountId) return
  verifiedTerminals.set(canonicalWaitId(detail.data.request_id), detail.result)
  if (props.compact) {
    if (attempt.value && canonicalWaitId(attempt.value.request_id) === canonicalWaitId(detail.data.request_id)) applyVerified(attempt.value)
  } else {
    states[detail.data.request_id] = { data: detail.data, result: detail.result, busy: false, error: '' }
    refreshCache()
    void refreshList()
    emit('settled')
  }
}
function applyVerified(data) {
  const result = verifiedTerminals.get(canonicalWaitId(data.request_id))
  if (!result) return false
  outcome.value = result
  unknown.value = false
  formError.value = ''
  attempt.value = null
  return true
}
async function confirm() {
  if (busy.value || props.sessionPending || verifying.value || unknown.value || outcome.value?.code === 'WAIT_JOINED') return
  const run = epoch
  const fresh = !attempt.value
  formError.value = ''
  if (fresh && (!maxDuration.value || listStatus.value !== 'verified')) {
    formError.value = '等待时长限制尚未核对，请重试读取等待规则'
    return
  }
  if (fresh && !isWaitDuration(duration.value, maxDuration.value)) {
    fieldError.value = `预计使用时长须为 1–${maxDuration.value} 分钟的整数`
    return
  }
  if (fresh) attempt.value = { request_id: crypto.randomUUID(), device_id: props.target.device_id,
    duration_minutes: duration.value }
  const data = attempt.value
  busy.value = true
  formError.value = ''
  fieldError.value = ''
  try {
    const result = await joinWait(props.accountId, data, controller.signal)
    if (!current(run)) return
    if (applyVerified(data)) return
    outcome.value = result
    unknown.value = false
    acceptWaitResult(props.accountId, data, result)
    attempt.value = null
  } catch (failure) {
    if (!current(run)) return
    if (identityError(failure)) return
    if (applyVerified(data)) return
    if (failure.code === 'WAIT_NOT_SAVED') {
      formError.value = failure.message
      attempt.value = null
      return
    }
    if (fresh && failure.code === 'INVALID_INPUT' && failure.status === 400
      && failure.payload?.field_errors && Object.keys(failure.payload.field_errors).length) {
      fieldError.value = failure.payload.field_errors.duration_minutes ?? failure.message
      clearWaitCache(props.accountId, data)
      attempt.value = null
    } else {
      unknown.value = true
      formError.value = failure.message
    }
  } finally { if (mounted) { busy.value = false; drain() } }
}
async function recover(data, operation) {
  if (!isWaitInput(data) || props.sessionPending || verifying.value || states[data.request_id]?.busy) return
  const run = epoch
  states[data.request_id] = { ...states[data.request_id], data, busy: true, error: '' }
  const state = states[data.request_id]
  try {
    let record = state.record ?? null
    if (operation === 'query' || !record) {
      try { record = await queryWaitRequest(props.accountId, data, controller.signal) }
      catch (failure) { if (operation === 'query' || failure.code !== 'WAIT_REQUEST_NOT_FOUND' || failure.status !== 404) throw failure }
    }
    if (!current(run)) { queued.set(data.request_id, data); return }
    state.record = record
    if (operation !== 'query' && !record && !isWaitDuration(data.duration_minutes, maxDuration.value ?? 0)) {
      state.error = '原等待尚未查到，时长超出当前可申请范围；原编号和参数已保留，请继续查询或另开新申请修正。'
      return
    }
    const result = operation === 'query' ? record.result : await joinWait(props.accountId, data, controller.signal, record)
    if (!current(run)) { queued.set(data.request_id, data); return }
    state.record = record ?? state.record
    state.result = result
    acceptWaitResult(props.accountId, data, result)
  } catch (failure) {
    if (!current(run)) { queued.set(data.request_id, data); return }
    if (identityError(failure)) queued.set(data.request_id, data)
    else state.error = failure.code === 'WAIT_REQUEST_NOT_FOUND'
      ? '未找到原等待回执，结果仍未知。请用原编号和原参数重试。' : failure.message
  } finally { if (mounted) { state.busy = false; drain() } }
}
watch(() => props.sessionPending, (pending) => {
  invalidateList()
  epoch++
  controller.abort()
  controller = new AbortController()
  busy.value = false
  for (const state of Object.values(states)) state.busy = false
  if (!pending) { refreshCache(); void refreshList() }
}, { flush: 'sync' })
onMounted(() => {
  refreshCache()
  void refreshList()
  tickTimer = setInterval(() => {
    if (clockAnchor) serverClock.value = new Date(clockAnchor.server + performance.now() - clockAnchor.local).toISOString()
  }, 1000)
  window.addEventListener('storage', refreshCache)
  window.addEventListener('gpu-wait-cache-changed', refreshCache)
  window.addEventListener('gpu-waits-settled', settled)
  window.addEventListener('gpu-claim-cache-changed', refreshClaimCache)
  window.addEventListener('gpu-wait-cancel-cache-changed', refreshCancelCache)
})
onBeforeUnmount(() => {
  mounted = false
  clearTimeout(pollTimer)
  clearInterval(tickTimer)
  queued.clear()
  epoch++
  controller.abort()
  window.removeEventListener('storage', refreshCache)
  window.removeEventListener('gpu-wait-cache-changed', refreshCache)
  window.removeEventListener('gpu-waits-settled', settled)
  window.removeEventListener('gpu-claim-cache-changed', refreshClaimCache)
  window.removeEventListener('gpu-wait-cancel-cache-changed', refreshCancelCache)
})
</script>

<template>
  <section v-show="!sessionPending && !verifying" :class="compact ? 'wait-confirm' : 'wait-panel'"
    :aria-label="compact ? '确认加入等待' : '我的等待'">
    <template v-if="compact">
      <p>{{ target.label }} · {{ duration }} 分钟</p>
      <label :for="durationId">{{ maxDuration ? `等待使用时长（分钟，1–${maxDuration}）` : '等待使用时长（分钟）' }}</label>
      <input :id="durationId" v-model="duration" inputmode="numeric" :disabled="busy || unknown || !!attempt || outcome?.code === 'WAIT_JOINED'"
        @keydown.enter.prevent.stop
        @input="outcome = null; fieldError = ''"
        :aria-invalid="fieldError ? 'true' : undefined" :aria-describedby="fieldError ? durationErrorId : undefined">
      <p v-if="fieldError" :id="durationErrorId" class="error" role="alert">{{ fieldError }}</p>
      <button v-if="listStatus !== 'verified'" type="button" :disabled="listStatus === 'loading'" @click="refreshList">重试读取等待规则</button>
      <p>只有点击确认才登记；等待不占用 GPU 时段。</p>
      <button type="button" :disabled="busy || unknown || !maxDuration || outcome?.code === 'WAIT_JOINED'" @click="confirm">
        {{ busy ? '正在确认等待…' : outcome?.code === 'WAIT_REJECTED' ? '重新确认加入等待（新申请）' : '确认加入等待' }}
      </button>
      <p v-if="formError" class="error" role="alert">{{ formError }}</p>
      <p v-if="unknown">请在「我的等待」核对原等待请求；原编号 {{ attempt?.request_id }}。</p>
      <template v-if="outcome">
        <p role="status">{{ outcome.message }}</p>
        <template v-if="outcome.wait">
          <p>原登记确认：等待 #{{ outcome.wait.id }} · 顺序 {{ outcome.wait.sequence }}</p>
          <p>登记时刻（北京时间）{{ time(outcome.wait.registered_at) }}</p>
        </template>
        <p v-if="outcome.issue?.detail">登记原因：{{ outcome.issue.detail }}</p>
        <p v-if="outcome.issue?.kind === 'FAULT' && !outcome.issue.end_at">恢复时间待确认</p>
      </template>
    </template>
    <template v-else>
      <h2>我的等待</h2>
      <p v-if="serverClock && listStatus === 'verified'">服务端时间（北京时间）{{ time(serverClock) }}</p>
      <button ref="refreshWaitControl" type="button" @click="refreshList">刷新等待记录</button>
      <p v-if="listError" class="error" role="alert">{{ listError }}</p>
      <p v-if="listStatus === 'loading'" role="status">正在核对等待记录…</p>
      <p v-else-if="listStatus === 'stale'">等待记录尚未核对，上次记录已隐藏，请重新刷新。</p>
      <p v-else-if="listStatus !== 'verified'">等待名额和记录尚未核对。</p>
      <p v-if="listStatus === 'verified' && occupied">本人已有等待占用名额。</p>
      <p v-else-if="listStatus === 'verified'">本人当前未占等待名额。</p>
      <ManagementTable name="等待记录" noun="等待" :rows="waitRows" :columns="waitColumns" :selected-id="selectedRecordId" :busy="listStatus==='loading'" :selection-disabled="claimBusy||claimSubmitting||!!cancelTarget" empty-text="暂无等待记录。设备申请遇到冲突时，可核对后主动加入等待。" @select="selectedRecordId=$event" @filter-change="!claimBusy&&!claimSubmitting&&!cancelTarget&&(selectedRecordId=null)" />
      <article v-for="record in listStatus === 'verified' ? waits : []" v-show="selectedRecordId===record.id" :key="record.id" class="wait-record selected-wait-record" :id="`wait-record-${record.id}`">
        <h3>等待 #{{ record.id }} · {{ labels[record.status] }}</h3>
        <p v-if="record.status === 'AFFECTED' && record.affected_issue">{{ record.affected_issue.kind === 'FAULT' ? '故障' : '维护' }} #{{ record.affected_issue.id }} · {{ record.affected_issue.reason || '交接受阻' }}。保留原名额和顺序，等待可交接。</p>
        <p>{{ record.server }} · {{ record.gpu_identifier }} · {{ record.duration_minutes ?? '待确认' }} 分钟</p>
        <p>登记时刻（北京时间）{{ time(record.registered_at) }} · 顺序 {{ record.sequence ?? '待确认' }}</p>
        <p v-if="record.allocation?.outcome === 'CLAIM_EXPIRED'">领取超时，等待已结束，名额已释放；需要时请重新加入等待。</p>
        <p v-if="record.allocation?.outcome === 'CLAIM_PROCESSING_TIMEOUT'">{{ ['WAITING', 'AFFECTED', 'READY', 'PROCESSING'].includes(record.status)
          ? '处理超时，已按原顺序恢复排队并保留名额；当前资格请以最新分配为准。'
          : '原分配处理超时，曾按原顺序恢复排队；当前等待已结束，名额已释放。' }}</p>
        <button v-if="['WAITING', 'AFFECTED', 'READY', 'PROCESSING'].includes(record.status)" type="button"
          :ref="(element) => element ? cancelControls.set(record.id, element) : cancelControls.delete(record.id)"
          @click="prepareCancel(record)">取消等待 #{{ record.id }}</button>
        <template v-if="record.allocation">
          <p role="status">{{ record.allocation.status === 'CLOSED' ? '原领取资格已结束' : record.allocation.notification }} · 分配 #{{ record.allocation.id }}</p>
          <p>首次可见（北京时间）{{ time(record.allocation.visible_at) }}</p>
          <p>领取截止（北京时间）{{ time(record.allocation.expires_at) }} · 本次窗口 {{ record.allocation.window_seconds / 60 }} 分钟</p>
          <a :href="`#claim-allocation-${record.allocation.id}`" :aria-disabled="claimBusy || claimSubmitting ? 'true' : undefined"
            @click.prevent="inspectClaim(record.allocation)">核对领取信息 · 分配 #{{ record.allocation.id }}</a>
        </template>
      </article>
      <section v-if="cancelTarget" aria-label="确认取消等待" @keydown.esc.stop.prevent="keepWaiting">
        <h3 ref="cancelHeading" tabindex="-1">确认取消等待 #{{ cancelTarget.wait_id }}</h3>
        <p>取消将结束本次等待并释放名额及原预留；重新加入将使用新顺序。</p>
        <p>原状态 {{ labels[cancelTarget.expected_status] }} · 原分配 #{{ cancelTarget.expected_allocation_id ?? '无' }}</p>
        <button type="button" :disabled="cancelStates[cancelTarget.request_id]?.busy" @click="performCancel(cancelTarget)">确认取消等待</button>
        <button type="button" :disabled="cancelStates[cancelTarget.request_id]?.busy" @click="keepWaiting">保留等待</button>
      </section>
      <section v-if="cancelDisplayed.length || cancelWarning" aria-label="原取消请求核对">
        <h3>原取消请求核对</h3>
        <p v-if="cancelWarning" class="error" role="alert">{{ cancelWarning }}</p>
        <article v-for="data in cancelDisplayed" :key="data.request_id">
          <p>原取消编号 {{ data.request_id }} · 等待 #{{ data.wait_id }} · 原分配 #{{ data.expected_allocation_id ?? '无' }}</p>
          <p v-if="cancelStates[data.request_id]?.result" role="status">{{ cancelStates[data.request_id].result.message }}</p>
          <p v-if="cancelStates[data.request_id]?.result">原取消决定时刻（北京时间）：{{ cancelStates[data.request_id].result.decided_at === null
            ? '原时刻未知，待确认' : time(cancelStates[data.request_id].result.decided_at) }}</p>
          <template v-else>
            <p>取消结果尚未确认，请核对原结果；原编号和目标已保留。</p>
            <button type="button" :disabled="cancelStates[data.request_id]?.busy" @click="performCancel(data, 'query')">查询原取消结果</button>
            <button type="button" :disabled="cancelStates[data.request_id]?.busy" @click="performCancel(data)">同号重试取消</button>
          </template>
          <p v-if="cancelStates[data.request_id]?.error" class="error" role="alert">{{ cancelStates[data.request_id].error }}</p>
        </article>
      </section>
      <p v-if="claimError" class="error" role="alert">{{ claimError }}</p>
      <section v-if="claimLookups.length || claimLookupWarning" aria-label="未确认领取原分配">
        <h3>未确认领取原分配</h3>
        <p v-if="claimLookupWarning" class="error" role="alert">{{ claimLookupWarning }}</p>
        <article v-for="allocation in claimLookups" :key="allocation.id">
          <p>原分配 #{{ allocation.id }} · {{ allocation.server }} · {{ allocation.gpu_identifier }}，结果尚未核对。</p>
          <button type="button" :disabled="claimBusy || claimSubmitting || listStatus !== 'verified'"
            @click="inspectClaim(allocation)">核查原分配 #{{ allocation.id }}</button>
        </article>
      </section>
      <section v-if="claimDetail && listStatus === 'verified'" :id="`claim-allocation-${claimDetail.allocation.id}`" aria-label="本次领取信息">
        <h3>领取分配 #{{ claimDetail.allocation.id }}</h3>
        <p>{{ claimDetail.allocation.server }} · {{ claimDetail.allocation.gpu_identifier }} · {{ claimDetail.allocation.duration_minutes }} 分钟</p>
        <p>领取截止（北京时间）{{ time(claimDetail.allocation.expires_at) }}</p>
        <p v-if="!claimResult && !claimDetail.processing">{{ claimWithinWindow ? '本次仍在领取窗口内' : '本次当前不可领取，请刷新等待记录' }}</p>
        <p v-if="!claimResult && !claimDetail.processing">{{ claimDetail.message }}</p>
        <p v-if="claimResult || claimDetail.processing" role="status">{{ claimResult?.message ?? '领取处理中' }}</p>
        <button v-if="claimWithinWindow && !claimResult" type="button" :disabled="claimSubmitting" @click="claim">确认领取并登记开始</button>
        <template v-if="claimUnknown || claimDetail.processing || !claimVerified">
          <p>原分配 #{{ claimDetail.allocation.id }}；请核查原结果。</p>
          <button type="button" :disabled="claimBusy || claimSubmitting" @click="inspectClaim(claimDetail.allocation)">核查原领取结果</button>
          <button v-if="claimUnknown" type="button" :disabled="claimSubmitting" @click="claim">按原分配重试领取</button>
        </template>
        <template v-if="claimResult?.code === 'CLAIM_CONFIRMED'">
          <p>原领取回执：用卡 #{{ claimResult.usage.id }} · {{ claimResult.usage.server }} · {{ claimResult.usage.gpu_identifier }}</p>
          <p>原确认用卡起止（北京时间）{{ time(claimResult.usage.start_at) }}–{{ time(claimResult.usage.end_at) }}</p>
          <p>领取时预计结束：{{ time(claimResult.usage.estimated_end_at) }}。当前状态、续用、预计结束和释放请查看下方「我的用卡」。</p>
        </template>
        <p v-for="(conflict, index) in claimResult?.conflicts ?? []" :key="index">{{ conflict.message }}：{{ time(conflict.overlap.start_at) }}–{{ time(conflict.overlap.end_at) }}</p>
      </section>
      <details class="record-audit" :open="!!warning||displayed.some(data=>!states[data.request_id]?.result)"><summary>提交记录与结果核对</summary>
      <h3>原等待请求核对</h3>
      <p v-if="warning" class="error" role="alert">{{ warning }}</p>
      <p v-if="!displayed.length && !warning">暂无未确认等待请求</p>
      <article v-for="data in displayed" :key="data.request_id" class="wait-request">
        <p>原请求编号 {{ data.request_id }}</p>
        <p>原参数：GPU #{{ data.device_id }} · {{ data.duration_minutes }} 分钟</p>
        <template v-if="states[data.request_id]?.result">
          <p role="status">原结果：{{ states[data.request_id].result.message }}</p>
          <template v-if="states[data.request_id].result.wait">
            <p>原登记确认：等待 #{{ states[data.request_id].result.wait.id }} · 顺序 {{ states[data.request_id].result.wait.sequence }}</p>
            <p>原登记时刻（北京时间）{{ time(states[data.request_id].result.wait.registered_at) }}</p>
          </template>
          <p v-if="states[data.request_id].result.issue?.detail">登记原因：{{ states[data.request_id].result.issue.detail }}</p>
          <p v-if="states[data.request_id].result.issue?.kind === 'FAULT' && !states[data.request_id].result.issue.end_at">恢复时间待确认</p>
          <p>当前状态请查看上方等待记录。</p>
        </template>
        <template v-else>
          <p>等待结果还没确认，原编号和参数已保留。</p>
          <button type="button" :disabled="states[data.request_id]?.busy" @click="recover(data, 'query')">查询原等待请求</button>
          <button type="button" :disabled="states[data.request_id]?.busy" @click="recover(data, 'retry')">原编号重试等待</button>
        </template>
        <p v-if="states[data.request_id]?.error" class="error" role="alert">{{ states[data.request_id].error }}</p>
      </article>
      </details>
    </template>
  </section>
</template>

<style scoped>
.wait-panel { margin-top: 1rem; padding: 1.25rem; border: 1px solid var(--line); border-radius: .5rem; background: var(--surface); }
.wait-confirm { margin-block: .75rem; }
.wait-record, .wait-request { border-top: 1px solid var(--line); padding-block: .75rem; overflow-wrap: anywhere; }
button { width: auto; margin: .25rem .5rem .25rem 0; }
</style>
