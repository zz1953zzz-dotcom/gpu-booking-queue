<script setup>
import { computed, onUnmounted, reactive, ref, watch } from 'vue'
import { maintenanceRequest, beijingStart, request, isDeviceList, readMaintenanceWrites, retainMaintenanceWrite, clearMaintenanceWrite } from './api.js'
const props = defineProps({ accountId: { type: Number, required: true }, deviceSession: String, sessionPending: Boolean, sessionUnverified: Boolean })
const emit = defineEmits(['session-changed', 'activated'])
const plans = ref([]), devices = ref([]), selected = ref(null), error = ref(''), busy = ref(false), stale = ref(false)
const feedback = ref(null), uncertain = ref(false), storageWarning = ref('')
let savedDraft = '', pendingWrite = null, maintenanceTimes = {}, rowTimes = new WeakMap()
const dirty = computed(() => selected.value && JSON.stringify(draft) !== savedDraft)
const draft = reactive({ device_id: '', start_at: '', end_at: '', reason: '', adjustments: [] })
let generation = 0, controller, saveReceipt, activateReceipt
const labels = { ACTIVE: '已生效', DISPUTED: '挂起 · 争议', PENDING: '挂起 · 待确认', READY: '挂起 · 待最新复检' }
const opinions = { PENDING: '待确认', AGREE: '同意', DISAGREE: '不同意' }
const format = (v) => new Intl.DateTimeFormat('zh-CN', { timeZone: 'Asia/Shanghai', dateStyle: 'short', timeStyle: 'medium', hourCycle: 'h23' }).format(new Date(v)) + (v.match(/\.([0-9]+)(?=Z|[+-][0-9]{2}:[0-9]{2}$)/)?.[0] ?? '')
const period = (v) => `${format(v.start_at)} — ${format(v.end_at)}`
const local = (v) => { const date = new Date(Date.parse(v) + 8 * 3600000); return date.toISOString().slice(0, 19) }
const label = (d) => `${d.server} · ${d.gpu_identifier}`
function restorePending() {
  const cache = readMaintenanceWrites(props.accountId)
  storageWarning.value = cache.warning
  if (!pendingWrite && cache.entries.length) {
    pendingWrite = cache.entries[0]
    markUnknown()
  }
  return !!pendingWrite || !!storageWarning.value
}
function finishPending() {
  if (pendingWrite) clearMaintenanceWrite(props.accountId, pendingWrite)
  pendingWrite = null; uncertain.value = false
}
function originalTime(value, source) {
  return source && !source.edited && value === source.display ? source.iso : beijingStart(value)
}
function editTime(field, row) {
  const source = row ? rowTimes.get(row) : maintenanceTimes
  if (source?.[field]) source[field].edited = true
}
function markUnknown() {
  uncertain.value = true
  error.value = '写入结果尚未确认。请按原请求编号核对，表单已保留。'
}
function invalidate() {
  if (pendingWrite) markUnknown()
  generation++; controller?.abort(); busy.value = false; plans.value = []; devices.value = []; feedback.value = null
}
function upsert(plan) { plans.value = [plan, ...plans.value.filter((p) => p.id !== plan.id)] }

function identity(failure) {
  if (['AUTH_REQUIRED', 'SESSION_EXPIRED', 'FORBIDDEN', 'SESSION_CHANGED', 'CSRF_FAILED'].includes(failure.code)) {
    invalidate(); emit('session-changed'); return true
  }
  return false
}
async function run(action, reconciling = false) {
  if (props.sessionPending || props.sessionUnverified || busy.value) return
  const gen = generation, binding = props.deviceSession
  controller = new AbortController(); busy.value = true; error.value = ''
  try { await action({ deviceSession: binding, signal: controller.signal }, () => gen === generation && binding === props.deviceSession) }
  catch (failure) {
    if (gen !== generation) return
    if (!identity(failure)) {
      if (pendingWrite && ((uncertain.value && !reconciling)
        || ['NETWORK_ERROR', 'RESPONSE_UNREADABLE', 'COORDINATION_UNAVAILABLE', 'MAINTENANCE_STORAGE_UNAVAILABLE'].includes(failure.code) || failure.status >= 500)) {
        markUnknown()
      } else {
        error.value = failure.message
        try { finishPending() } catch (storageFailure) { markUnknown(); error.value = storageFailure.message }
        activateReceipt = null
      }
      if (failure.code === 'MAINTENANCE_STORAGE_UNAVAILABLE') storageWarning.value = failure.message
      feedback.value = failure.payload
      if (['STALE_VERSION', 'STALE_DECISION', 'STALE_RESERVATION'].includes(failure.code)) stale.value = true
    }
  } finally { if (gen === generation) busy.value = false }
}
async function load() {
  await run(async (options, current) => {
    const [reply, inventory] = await Promise.all([maintenanceRequest('plans', options), request('devices', {
      signal: options.signal, expectedStatus: 200, headers: { 'X-Device-Session': props.deviceSession } })])
    if (!current()) return
    if (!isDeviceList(inventory)) throw new Error('设备列表读取失败')
    plans.value = reply.plans; devices.value = inventory.devices
    restorePending()
    if (selected.value && !uncertain.value) {
      const latest = reply.plans.find((plan) => plan.id === selected.value.id)
      if (!latest) { stale.value = true; return }
      if (latest.current.version !== selected.value.current.version) stale.value = true
      selected.value = latest
    }
  })
}
function open(plan) {
  upsert(plan)
  selected.value = plan; stale.value = false; uncertain.value = false; pendingWrite = null; feedback.value = null; error.value = ''; saveReceipt = null; activateReceipt = null
  const v = plan.current
  Object.assign(draft, { device_id: v.device.id, start_at: local(v.start_at), end_at: local(v.end_at), reason: v.reason,
    adjustments: v.adjustments.map((r) => ({ reservation_id: r.reservation_id, device_id: r.after.device.id,
      start_at: local(r.after.start_at), end_at: local(r.after.end_at), min_memory_gb: r.after.min_memory_gb })) })
  maintenanceTimes = Object.fromEntries(['start_at', 'end_at'].map((field) => [field, { iso: v[field], display: draft[field], edited: false }]))
  rowTimes = new WeakMap()
  draft.adjustments.forEach((row, index) => rowTimes.set(row, Object.fromEntries(['start_at', 'end_at'].map((field) =>
    [field, { iso: v.adjustments[index].after[field], display: row[field], edited: false }]))))
  savedDraft = JSON.stringify(draft)
  restorePending()
}
function fresh() {
  if (restorePending()) return
  maintenanceTimes = {}; rowTimes = new WeakMap()
  selected.value = null; stale.value = false; uncertain.value = false; pendingWrite = null; feedback.value = null; error.value = ''; saveReceipt = null; activateReceipt = null
  Object.assign(draft, { device_id: '', start_at: '', end_at: '', reason: '', adjustments: [] })
}
function content() {
  return { device_id: Number(draft.device_id), start_at: originalTime(draft.start_at, maintenanceTimes.start_at), end_at: originalTime(draft.end_at, maintenanceTimes.end_at), reason: draft.reason,
    adjustments: draft.adjustments.map((r) => ({ reservation_id: Number(r.reservation_id),
      ...(r.device_id ? { device_id: Number(r.device_id) } : {}), start_at: originalTime(r.start_at, rowTimes.get(r)?.start_at), end_at: originalTime(r.end_at, rowTimes.get(r)?.end_at),
      ...(r.min_memory_gb ? { min_memory_gb: r.min_memory_gb } : {}) })) }
}
function receipt(previous, body) {
  const key = JSON.stringify(body)
  return previous?.key === key ? previous : { key, body: { ...body, request_id: crypto.randomUUID() } }
}
async function save() {
  if (stale.value || uncertain.value || restorePending()) return
  await run(async (options, current) => {
    const body = { ...content(), ...(selected.value ? { expected_version: selected.value.current.version } : {}) }
    saveReceipt = receipt(saveReceipt, body)
    pendingWrite = retainMaintenanceWrite(props.accountId, { path: selected.value ? `plans/${selected.value.id}/versions` : 'plans', data: saveReceipt.body })
    const reply = await maintenanceRequest(pendingWrite.path, { ...options, data: pendingWrite.data })
    if (!current()) return
    finishPending(); open(reply)
  })
}
async function activate() {
  if (!selected.value || stale.value || uncertain.value || dirty.value || restorePending()) return
  await run(async (options, current) => {
    activateReceipt = receipt(activateReceipt, { expected_version: selected.value.current.version })
    pendingWrite = retainMaintenanceWrite(props.accountId, { path: `plans/${selected.value.id}/activate`, data: activateReceipt.body })
    const reply = await maintenanceRequest(pendingWrite.path, { ...options, data: pendingWrite.data })
    if (!current()) return
    finishPending()
    feedback.value = reply; selected.value = { ...selected.value, status: 'ACTIVE', issue_id: reply.issue_id }; emit('activated')
    const plan = await maintenanceRequest(`plans/${selected.value.id}`, options)
    if (current()) { selected.value = plan; plans.value = [plan, ...plans.value.filter((p) => p.id !== plan.id)] }
  })
}
async function retryUnconfirmed() {
  if (!pendingWrite) return
  await run(async (options, current) => {
    const original = pendingWrite
    const reply = await maintenanceRequest(original.path, { ...options, data: original.data })
    if (!current()) return
    if (original.path.endsWith('/activate')) {
      finishPending()
      feedback.value = reply; emit('activated')
      const planId = Number(original.path.split('/')[1])
      const plan = await maintenanceRequest(`plans/${planId}`, options)
      if (current()) open(plan)
    } else { finishPending(); open(reply) }
    restorePending()
  }, true)
}
async function checkLatest() {
  if (!selected.value) return load()
  await run(async (options, current) => {
    const reply = await maintenanceRequest(`plans/${selected.value.id}`, options)
    if (current()) open(reply)
  })
}
watch(() => [props.sessionPending, props.sessionUnverified, props.deviceSession], () => {
  invalidate()
  if (!props.sessionPending && !props.sessionUnverified) { restorePending(); void load() }
}, { immediate: true, flush: 'sync' })
onUnmounted(invalidate)
</script>

<template>
  <section class="maintenance-plans" aria-labelledby="plans-title">
    <h2 id="plans-title">计划维护协调</h2>
    <p>保存为挂起方案；当前版逐人同意且最新复检通过后，维护与整批改排一起生效。时间均为北京时间。</p>
    <p v-if="sessionPending || sessionUnverified" role="status">正在核对登录身份…</p>
    <template v-else>
      <button type="button" :disabled="busy" @click="load">刷新方案列表</button>
      <button type="button" :disabled="busy || uncertain || !!storageWarning" @click="fresh">新建维护方案</button>
      <ul><li v-for="plan in plans" :key="plan.id"><button type="button" :disabled="busy || uncertain || !!storageWarning" @click="open(plan)">方案 {{ plan.id }} · 第 {{ plan.current.version }} 版 · {{ labels[plan.status] }}</button></li></ul>
      <h3>{{ selected ? `方案 ${selected.id} · 第 ${selected.current.version} 版` : '新建方案' }}</h3>
      <p v-if="selected && !uncertain">{{ labels[selected.status] }}</p>
      <form aria-label="维护协调方案" @submit.prevent="save">
        <fieldset :disabled="busy || selected?.status === 'ACTIVE' || stale || uncertain || !!storageWarning">
          <label>维护 GPU<select v-model="draft.device_id" aria-label="维护 GPU" required><option value="">请选择 GPU</option><option v-for="d in devices" :key="d.id" :value="d.id">{{ label(d) }}</option></select></label>
          <label>维护开始（北京时间）<input v-model="draft.start_at" @input="editTime('start_at')" type="datetime-local" step="1" required></label>
          <label>维护结束（北京时间）<input v-model="draft.end_at" @input="editTime('end_at')" type="datetime-local" step="1" required></label>
          <label>维护原因<textarea v-model="draft.reason" required maxlength="1000"></textarea></label>
          <fieldset v-for="(row, index) in draft.adjustments" :key="index">
            <legend>拟调整 {{ index + 1 }}</legend>
            <label>原预约编号<input v-model="row.reservation_id" type="number" min="1" required></label>
            <label>拟改 GPU<select v-model="row.device_id" aria-label="拟改 GPU"><option value="">沿用维护 GPU</option><option v-for="d in devices" :key="d.id" :value="d.id">{{ label(d) }}</option></select></label>
            <label>拟改开始<input v-model="row.start_at" @input="editTime('start_at', row)" type="datetime-local" step="1" required></label>
            <label>拟改结束<input v-model="row.end_at" @input="editTime('end_at', row)" type="datetime-local" step="1" required></label>
            <label>最低显存 GB（原资料缺失时补填）<input v-model="row.min_memory_gb" inputmode="decimal"></label>
            <button type="button" @click="draft.adjustments.splice(index, 1)">移除拟调整 {{ index + 1 }}</button>
          </fieldset>
          <button type="button" @click="draft.adjustments.push({ reservation_id: '', device_id: '', start_at: '', end_at: '', min_memory_gb: '' })">添加拟调整预约</button>
          <button type="submit">{{ selected ? '保存新版并重新确认' : '保存挂起方案' }}</button>
        </fieldset>
      </form>
      <p v-if="storageWarning" role="alert" class="error">{{ storageWarning }}</p>
      <p v-if="error" role="alert" class="error">{{ error }}</p>
      <p v-for="(message, field) in feedback?.field_errors" :key="field" class="error">{{ field }}：{{ message }}</p>
      <p v-if="uncertain" role="status">写入结果尚未确认，请按原请求编号核对后再操作。</p>
      <p v-if="stale">输入已保留。请先核对当前版；核对后须明确重新提交意见或方案。</p>
      <p v-if="pendingWrite">原请求编号：{{ pendingWrite.data.request_id }}</p>
      <p v-if="pendingWrite?.data.device_id">维护 GPU {{ pendingWrite.data.device_id }} · {{ pendingWrite.data.start_at }} — {{ pendingWrite.data.end_at }} · {{ pendingWrite.data.reason }}</p>
      <button v-if="uncertain" type="button" :disabled="busy" @click="retryUnconfirmed">按原请求编号核对写入</button>
      <button v-if="selected && !uncertain" type="button" :disabled="busy" @click="checkLatest">查看当前版（替换表单）</button>
      <template v-if="selected && !uncertain">
        <p v-if="dirty">草稿尚未保存，请保存新版或查看当前版还原后再生效。</p>
        <h3>已保存当前版核对</h3>
        <p>{{ label(selected.current.device) }} · {{ period(selected.current) }} · {{ selected.current.reason }}</p>
        <article v-for="r in selected.current.adjustments" :key="r.reservation_id">
          <p>预约 {{ r.reservation_id }} · 成员 {{ r.owner_id }} · 原版本 {{ r.original_version }}</p>
          <p>原：{{ label(r.before.device) }} · {{ period(r.before) }}</p>
          <p>拟：{{ label(r.after.device) }} · {{ period(r.after) }} · 最低显存 {{ r.after.min_memory_gb }} GB</p>
        </article>
        <h3>逐人确认进度</h3>
        <p v-if="!selected.current.decisions.length">本版无须改排确认；使用与预留仍须真实解除。</p>
        <p v-for="d in selected.current.decisions" :key="d.member_id">成员 {{ d.member_id }}：{{ opinions[d.decision] }} · 意见序号 {{ d.decision_revision }}</p>
        <button v-if="selected.status !== 'ACTIVE'" type="button" :disabled="busy || stale || dirty || uncertain" @click="activate">最新复检并整批生效</button>
        <div v-for="(f, i) in selected.feedback" :key="i">
          <p>{{ format(f.checked_at) }} · {{ f.message }}</p>
          <p v-for="(c, index) in f.conflicts" :key="index">{{ c.code }} · {{ c.source.type }} {{ c.source.id }} · 交集 {{ period(c.overlap) }}</p>
        </div>
      </template>
      <div v-if="feedback" role="status">
        <p>{{ feedback.message }}</p>
        <p v-for="(c, i) in feedback.conflicts" :key="i">{{ c.code }} · {{ c.source.type }} {{ c.source.id }} · 交集 {{ period(c.overlap) }}</p>
      </div>
      <p v-if="busy" role="status">正在核对维护方案…</p>
    </template>
  </section>
</template>

<style scoped>
.maintenance-plans { width: min(100%, 44rem); margin-top: 1.5rem; padding: 1.5rem; border: 1px solid var(--line); border-radius: 1rem; background: var(--surface); overflow-wrap: anywhere; }
fieldset { display: grid; gap: .5rem; min-width: 0; border: 0; padding: 0; }
fieldset fieldset, article { margin-block: .6rem; padding: 1rem; border: 1px solid var(--line); border-radius: .45rem; }
label { display: grid; gap: .3rem; } select, textarea { width: 100%; min-height: 2.8rem; font: inherit; color: inherit; padding: .5rem; border: 1px solid var(--control-border); border-radius: .45rem; } button { margin-block: .25rem; } ul { list-style: none; padding: 0; }
</style>
