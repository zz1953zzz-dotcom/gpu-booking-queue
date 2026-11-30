<script setup>
import { nextTick, onUnmounted, reactive, ref, watch } from 'vue'
import { beijingStart, isDeviceList, previewMaintenance, request, stripPreviewReason } from './api.js'

const props = defineProps({ deviceSession: { type: String, required: true }, sessionPending: Boolean, sessionUnverified: Boolean })
const emit = defineEmits(['session-changed'])
const draft = reactive({ device_id: '', start_at: '', end_at: '', reason: '', adjustments: [] })
const devices = ref([])
const result = ref(null)
const busy = ref(false)
const loading = ref(false)
const error = ref('')
const fieldErrors = ref({})
let generation = 0
let listGeneration = 0
let controller = null
let listController = null
const verifying = ref(false)
let rowId = 0
const identityErrors = ['AUTH_REQUIRED', 'SESSION_EXPIRED', 'FORBIDDEN', 'SESSION_CHANGED', 'CSRF_FAILED']

function invalidate() {
  generation++
  controller?.abort()
  controller = null
  result.value = null
  busy.value = false
  error.value = ''
  fieldErrors.value = {}
}
function identityFailure() {
  invalidate()
  devices.value = []
  listGeneration++
  listController?.abort()
  verifying.value = true
  emit('session-changed')
}
async function loadDevices() {
  if (props.sessionPending || props.sessionUnverified) return
  const version = ++listGeneration
  const binding = props.deviceSession
  listController?.abort()
  const abort = new AbortController()
  listController = abort
  loading.value = true
  error.value = ''
  try {
    const reply = await request('devices', { expectedStatus: 200, signal: abort.signal,
      headers: { 'X-Device-Session': binding } })
    if (version !== listGeneration || props.sessionPending || props.sessionUnverified || props.deviceSession !== binding) return
    if (!isDeviceList(reply)) throw new Error('设备列表尚未核对，请重试')
    devices.value = reply.devices
  } catch (failure) {
    if (version !== listGeneration) return
    if (identityErrors.includes(failure.code)) identityFailure()
    else error.value = failure.message
  } finally {
    if (version === listGeneration) loading.value = false
  }
}
function addAdjustment() {
  draft.adjustments.push({ key: ++rowId, reservation_id: '', device_id: '', start_at: '', end_at: '' })
}
function inputSnapshot() {
  const data = { device_id: Number(draft.device_id), start_at: beijingStart(draft.start_at),
    end_at: beijingStart(draft.end_at), reason: draft.reason,
    adjustments: draft.adjustments.map((row) => ({ reservation_id: Number(row.reservation_id),
      ...(row.device_id ? { device_id: Number(row.device_id) } : {}),
      start_at: beijingStart(row.start_at), end_at: beijingStart(row.end_at) })) }
  const missing = {}
  for (const [field, message] of [['device_id', '请选择维护 GPU'], ['start_at', '请填写维护开始'],
    ['end_at', '请填写维护结束']]) if (!draft[field]) missing[field] = message
  if (!stripPreviewReason(draft.reason)) missing.reason = '请填写维护原因'
  draft.adjustments.forEach((row, index) => {
    for (const [field, message] of [['reservation_id', '请填写原预约编号'], ['start_at', '请填写拟改开始'],
      ['end_at', '请填写拟改结束']]) if (!row[field]) missing[`adjustments.${index}.${field}`] = message
  })
  if (Object.keys(missing).length) {
    throw Object.assign(new Error('请检查预览条件'), { payload: { field_errors: missing } })
  }
  return data
}
async function submit() {
  if (props.sessionPending || props.sessionUnverified || verifying.value) return
  invalidate()
  const version = generation
  const binding = props.deviceSession
  const original = JSON.stringify(draft)
  const abort = new AbortController()
  controller = abort
  busy.value = true
  try {
    const data = inputSnapshot()
    const reply = await previewMaintenance(binding, data, abort.signal)
    if (version !== generation || props.deviceSession !== binding || props.sessionPending || props.sessionUnverified
      || original !== JSON.stringify(draft)) return
    result.value = reply
  } catch (failure) {
    if (version !== generation || props.sessionPending || props.sessionUnverified) return
    if (identityErrors.includes(failure.code)) identityFailure()
    else {
      error.value = failure.code === 'RESPONSE_UNREADABLE' ? '预览尚未核对，请重试' : failure.message
      fieldErrors.value = failure.payload?.field_errors ?? {}
      await nextTick()
      if (version === generation && !props.sessionPending && !props.sessionUnverified) {
        document.getElementById(fieldInfo(Object.keys(fieldErrors.value)[0]).control)?.focus()
      }
    }
  } finally {
    if (version === generation) busy.value = false
  }
}
const format = (value) => value === null ? '待确认' : new Intl.DateTimeFormat('zh-CN', {
  timeZone: 'Asia/Shanghai', year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', second: '2-digit', hourCycle: 'h23',
}).format(new Date(value)) + (value.match(/\.(\d+)(?=Z|[+-]\d{2}:\d{2}$)/)?.[1] ? `.${value.match(/\.(\d+)(?=Z|[+-]\d{2}:\d{2}$)/)[1]}` : '')
const period = (row) => `${format(row.start_at)} — ${format(row.end_at)}`
const statusLabels = { CONFIRMED: '已确认', READY: '待领取', PROCESSING: '领取处理中', WAITING: '等待中' }
const label = (device) => `${device.server} · ${device.gpu_identifier}`
const errorId = (field) => `maintenance-error-${field.replaceAll('.', '-')}`
const errorDescription = (field) => fieldErrors.value[field] ? errorId(field) : 'maintenance-errors'
function fieldInfo(field = '') {
  const fields = { device_id: ['维护 GPU', 'maintenance-device'], start_at: ['维护开始', 'maintenance-start'],
    end_at: ['维护结束', 'maintenance-end'], reason: ['维护原因', 'maintenance-reason'] }
  if (fields[field]) return { label: fields[field][0], control: fields[field][1] }
  const row = field.match(/^adjustments\.(\d+)\.(reservation_id|device_id|start_at|end_at|request)$/)
  const rowFields = { reservation_id: ['原预约编号', 'id'], device_id: ['拟改 GPU', 'device'],
    start_at: ['拟改开始', 'start'], end_at: ['拟改结束', 'end'], request: ['预约资料', 'id'] }
  if (row && draft.adjustments[Number(row[1])]) return {
    label: `拟调整 ${Number(row[1]) + 1} · ${rowFields[row[2]][0]}`,
    control: `adjustment-${rowFields[row[2]][1]}-${draft.adjustments[Number(row[1])].key}`,
  }
  return { label: '预览条件', control: '' }
}
watch(draft, invalidate, { deep: true, flush: 'sync' })
watch(() => [props.sessionPending, props.sessionUnverified, props.deviceSession], () => {
  invalidate()
  devices.value = []
  listGeneration++
  listController?.abort()
  loading.value = false
  if (!props.sessionPending && !props.sessionUnverified) {
    verifying.value = false
    void loadDevices()
  }
}, { immediate: true, flush: 'sync' })
onUnmounted(() => { invalidate(); listGeneration++; listController?.abort() })
</script>

<template>
  <section class="maintenance-preview device-panel" aria-labelledby="maintenance-preview-title">
    <h2 id="maintenance-preview-title">计划维护影响预览</h2>
    <p>仅预览，原安排保持不变，尚未保存或生效。预览只代表查询时的快照，请在核对时重新查询。</p>
    <p v-if="sessionPending || sessionUnverified || verifying" role="status">正在核对登录身份，旧预览已撤下。</p>
    <template v-else>
      <p v-if="loading" role="status">正在读取 GPU 列表…</p>
      <form aria-label="维护影响预览" novalidate @submit.prevent="submit">
        <fieldset :disabled="loading">
          <label for="maintenance-device">维护 GPU</label>
          <select id="maintenance-device" v-model="draft.device_id" :aria-invalid="!!fieldErrors.device_id" :aria-describedby="errorDescription('device_id')" required>
            <option value="">请选择 GPU</option>
            <option v-for="device in devices" :key="device.id" :value="device.id">{{ label(device) }}</option>
          </select>
          <label for="maintenance-start">维护开始（北京时间，UTC+08:00）</label>
          <input id="maintenance-start" v-model="draft.start_at" type="datetime-local" step="1" :aria-invalid="!!fieldErrors.start_at" :aria-describedby="errorDescription('start_at')" required>
          <label for="maintenance-end">维护结束（北京时间，UTC+08:00）</label>
          <input id="maintenance-end" v-model="draft.end_at" type="datetime-local" step="1" :aria-invalid="!!fieldErrors.end_at" :aria-describedby="errorDescription('end_at')" required>
          <label for="maintenance-reason">维护原因</label>
          <textarea id="maintenance-reason" v-model="draft.reason" :aria-invalid="!!fieldErrors.reason" :aria-describedby="errorDescription('reason')" required></textarea>
          <h3>拟调整预约</h3>
          <p>从下方重叠预约取得原编号，可添加多条假设；拟改时段和设备是否可获批准需后续另行核对。</p>
          <fieldset v-for="(row, index) in draft.adjustments" :key="row.key">
            <legend>拟调整 {{ index + 1 }}</legend>
            <label :for="`adjustment-id-${row.key}`">原预约编号 {{ index + 1 }}</label>
            <input :id="`adjustment-id-${row.key}`" v-model="row.reservation_id" type="number" min="1" step="1" :aria-invalid="!!fieldErrors[`adjustments.${index}.reservation_id`]" :aria-describedby="errorDescription(`adjustments.${index}.reservation_id`)">
            <label :for="`adjustment-device-${row.key}`">拟改 GPU {{ index + 1 }}</label>
            <select :id="`adjustment-device-${row.key}`" v-model="row.device_id" :aria-invalid="!!fieldErrors[`adjustments.${index}.device_id`]" :aria-describedby="errorDescription(`adjustments.${index}.device_id`)">
              <option value="">沿用原 GPU</option>
              <option v-for="device in devices" :key="device.id" :value="device.id">{{ label(device) }}</option>
            </select>
            <label :for="`adjustment-start-${row.key}`">拟改开始 {{ index + 1 }}（北京时间）</label>
            <input :id="`adjustment-start-${row.key}`" v-model="row.start_at" type="datetime-local" step="1" :aria-invalid="!!fieldErrors[`adjustments.${index}.start_at`]" :aria-describedby="errorDescription(`adjustments.${index}.start_at`)">
            <label :for="`adjustment-end-${row.key}`">拟改结束 {{ index + 1 }}（北京时间）</label>
            <input :id="`adjustment-end-${row.key}`" v-model="row.end_at" type="datetime-local" step="1" :aria-invalid="!!fieldErrors[`adjustments.${index}.end_at`]" :aria-describedby="errorDescription(`adjustments.${index}.end_at`)">
            <button type="button" @click="draft.adjustments.splice(index, 1)">移除拟调整 {{ index + 1 }}</button>
          </fieldset>
          <button type="button" @click="addAdjustment">添加拟调整</button>
          <button type="submit" :disabled="busy || !devices.length">{{ busy ? '正在预览…' : '预览维护影响' }}</button>
        </fieldset>
      </form>
      <p v-if="busy" role="status">正在读取统一快照…</p>
      <div id="maintenance-errors" :role="error ? 'alert' : undefined" :class="{ error: !!error }">
        <p v-if="error">{{ error }}</p>
        <p v-for="(message, field) in fieldErrors" :id="errorId(field)" :key="field">{{ fieldInfo(field).label }}：{{ message }}</p>
      </div>
      <p v-if="!devices.length && !loading && !error">当前没有可用的 GPU 列表，请核对设备登记或重新读取。</p>
      <button v-if="!devices.length && !loading" type="button" @click="loadDevices">重试读取 GPU</button>
      <div v-if="result" class="maintenance-result" role="region" aria-label="维护预览结果">
        <p role="status">预览已核对；仅预览，原安排保持不变。</p>
        <h3>{{ label(result.device) }}</h3>
        <p>拟维护：{{ period(result.maintenance) }}（北京时间）</p>
        <p>原因：{{ result.maintenance.reason }}</p>
        <p>快照时间：{{ format(result.server_time) }}（北京时间）</p>
        <template v-for="[key, title] in [['reservations', '重叠预约'], ['uses', '重叠用卡确认时段'], ['holds', '有效领取预留']]" :key="key">
          <h3>{{ title }}（{{ result[key].length }}）</h3>
          <p v-if="!result[key].length">无。</p>
          <article v-for="row in result[key]" :key="row.id">
            <p>编号 {{ row.id }} · {{ row.person.name }}（成员编号 {{ row.person.id }}）</p>
            <p>原确认时段：{{ period(row) }}</p>
            <p>维护交集：{{ period(row.overlap) }}</p>
            <p v-if="key === 'reservations'">版本 {{ row.version }} · {{ statusLabels[row.status] }}</p>
            <template v-if="key === 'uses'">
              <p>实际释放：{{ format(row.released_at) }}；预计结束：{{ format(row.estimated_end_at) }}</p>
              <p>预计更新时间：{{ format(row.estimate_updated_at) }}；释放核实时刻：{{ format(row.release_verified_at) }}</p>
            </template>
            <p v-if="key === 'holds'">{{ statusLabels[row.status] }} · 分配编号 {{ row.allocation_id ?? '无' }} · 可见 {{ format(row.visible_at) }} · 截止 {{ format(row.expires_at) }} · 处理中起点 {{ format(row.processing_started_at) }} · 处理截止 {{ format(row.processing_deadline_at) }}</p>
          </article>
        </template>
        <h3>本卡等待（{{ result.waiting.length }}）</h3>
        <p v-if="!result.waiting.length">无。</p>
        <p v-for="row in result.waiting" :key="row.id">编号 {{ row.id }} · {{ row.person.name }}（成员编号 {{ row.person.id }}）· {{ statusLabels[row.status] }} · 登记 {{ format(row.registered_at) }} · 原序号 {{ row.sequence ?? '待确认' }} · 申请时长 {{ row.duration_minutes ?? '待确认' }} 分钟</p>
        <h3>拟调整前后（{{ result.adjustments.length }}）</h3>
        <article v-for="row in result.adjustments" :key="row.reservation_id">
          <p>预约 {{ row.reservation_id }} · {{ row.person.name }}（成员编号 {{ row.person.id }}）</p>
          <p>原安排：{{ label(row.before.device) }} · 版本 {{ row.before.version }} · {{ period(row.before) }}</p>
          <p>拟改草案：{{ label(row.after.device) }} · {{ period(row.after) }}</p>
        </article>
        <h3>交接阻碍（{{ result.handoff_blockers.length }}）</h3>
        <p v-if="!result.handoff_blockers.length">无。</p>
        <article v-for="row in result.handoff_blockers" :key="row.id">
          <p>用卡 {{ row.id }} · {{ row.person.name }}（成员编号 {{ row.person.id }}）· 原确认时段 {{ period(row) }}</p>
          <p>{{ row.reasons.map((code) => code === 'USE_NOT_RELEASED' ? '实际未释放' : '释放待核实').join('；') }}；实际释放 {{ format(row.released_at) }}；预计结束 {{ format(row.estimated_end_at) }}</p>
        </article>
      </div>
    </template>
  </section>
</template>

<style scoped>
.maintenance-preview {
  width: min(100%, 42rem);
  margin-top: 1.5rem;
  padding: clamp(1.35rem, 5vw, 2.5rem);
  border: 1px solid var(--line);
  border-radius: 1rem;
  background: var(--surface);
  overflow-wrap: anywhere;
}
h2 { margin: 0; }
fieldset {
  display: grid;
  gap: 0.45rem;
  min-width: 0;
  margin: 0;
  padding: 0;
  border: 0;
}
fieldset fieldset, article {
  margin-block: 0.75rem;
  padding: 1rem;
  border: 1px solid var(--line);
  border-radius: 0.45rem;
}
legend { font-weight: 650; }
select, textarea {
  width: 100%;
  min-width: 0;
  min-height: 2.85rem;
  padding: 0.55rem 0.7rem;
  margin-bottom: 0.75rem;
  border: 1px solid var(--control-border);
  border-radius: 0.45rem;
  background: var(--surface);
  color: inherit;
  font: inherit;
}
textarea { min-height: 6rem; resize: vertical; }
.maintenance-result p { white-space: pre-wrap; }
</style>
