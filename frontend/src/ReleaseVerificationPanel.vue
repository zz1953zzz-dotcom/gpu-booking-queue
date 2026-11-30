<script setup>
import { nextTick, onUnmounted, ref, watch } from 'vue'
import { clearMaintenanceWrite, readMaintenanceWrites, retainMaintenanceWrite, releaseVerificationRequest } from './api.js'
const props = defineProps({ accountId: Number, deviceSession: String, sessionPending: Boolean, notificationTarget: Object })
const emit = defineEmits(['session-changed', 'changed'])
const rows = ref([]), drafts = ref({}), pending = ref(null), busy = ref(false), error = ref(''), notice = ref(''), warning = ref('')
const loaded = ref(false)
let generation = 0, controller
const format = new Intl.DateTimeFormat('zh-CN', { timeZone: 'Asia/Shanghai', dateStyle: 'short', timeStyle: 'medium', hourCycle: 'h23' })
function time(at) { return at ? format.format(new Date(at)) : '待确认' }
function draft(id) { return drafts.value[id] ??= { reason: '', evidence: '', task_finished: '', gpu_free: '' } }
function restore() { const cache = readMaintenanceWrites(props.accountId, 'release'); pending.value = cache.entries[0] ?? null; warning.value = cache.warning }
async function focusTarget() {
  if (props.notificationTarget?.type !== 'handoff') return
  await nextTick()
  document.getElementById(`release-case-${props.notificationTarget.id}`)?.focus()
}
async function refresh(options) {
  const reply = await releaseVerificationRequest('release-verifications', options)
  if (options.signal.aborted) return
  rows.value = reply.uses; loaded.value = true
  restore()
  await focusTarget()
}
async function run(action) {
  if (props.sessionPending || busy.value) return
  const current = generation
  controller = new AbortController(); busy.value = true; error.value = ''
  const options = { deviceSession: props.deviceSession, accountId: props.accountId, signal: controller.signal }
  try { await action(options) }
  catch (failure) {
    if (current !== generation) return
    if (['AUTH_REQUIRED', 'SESSION_EXPIRED', 'SESSION_CHANGED', 'FORBIDDEN', 'CSRF_FAILED'].includes(failure.code)) {
      rows.value = []; drafts.value = {}; emit('session-changed')
    }
    error.value = pending.value ? `核实写入结果尚未确认，请保留原编号。${failure.message}` : failure.message
  } finally { if (current === generation) busy.value = false }
}
function submit(row, operation) {
  void run(async (options) => {
    restore()
    if (warning.value) return
    if (row) {
      if (pending.value) return
      const input = draft(row.usage.id)
      const data = { request_id: crypto.randomUUID(), expected_version: row.version, expected_released_at: row.usage.released_at,
        ...(operation === 'mark' ? { reason: input.reason } : operation === 'verify'
          ? { evidence: input.evidence, task_finished: input.task_finished === 'yes', gpu_free: input.gpu_free === 'yes' } : {}) }
      pending.value = retainMaintenanceWrite(props.accountId, { path: `release-verifications/${row.usage.id}/${operation}`, data }, 'release')
    }
    const entry = pending.value
    if (!entry) return
    let reply
    try { reply = await releaseVerificationRequest(entry.path, { ...options, data: entry.data }) }
    catch (failure) {
      if (options.signal.aborted) return
      if (['STALE_VERIFICATION', 'VERIFICATION_REQUIRED', 'VERIFICATION_NOT_QUALIFIED', 'VERIFICATION_ALREADY_PENDING', 'USE_NOT_ACTIVE',
        'INVALID_INPUT', 'USE_NOT_FOUND', 'REQUEST_ID_ALREADY_USED'].includes(failure.code)) {
        clearMaintenanceWrite(props.accountId, entry, 'release'); pending.value = null
        await refresh(options)
      }
      throw failure
    }
    if (options.signal.aborted) return
    clearMaintenanceWrite(props.accountId, entry, 'release'); pending.value = null
    notice.value = `${reply.message} · 用卡 #${reply.case.usage.id}${reply.can_handoff ? ' · 可以交接' : ' · 仍有交接阻碍'}`
    emit('changed'); await refresh(options)
  })
}
watch(() => [props.sessionPending, props.accountId, props.deviceSession], (current, previous) => {
  if (previous && (current[1] !== previous[1] || current[2] !== previous[2])) drafts.value = {}
  generation++; controller?.abort(); loaded.value = false; busy.value = false; rows.value = []; pending.value = null; error.value = ''; notice.value = ''; warning.value = ''
  if (!props.sessionPending) { restore(); void run(refresh) }
}, { immediate: true })
watch(() => props.notificationTarget, focusTarget)
onUnmounted(() => { generation++; controller?.abort() })
</script>

<template>
  <section v-if="!sessionPending" class="device-panel" aria-labelledby="release-verification-title">
    <h2 id="release-verification-title">释放核实与代登记</h2>
    <button type="button" :disabled="busy" @click="run(refresh)">刷新核实记录（保留输入）</button>
    <p v-if="error || warning" role="alert" class="error">{{ error || warning }}</p>
    <p v-if="busy && !loaded">正在加载核实记录…</p>
    <p v-else-if="loaded && !rows.length && !error && !warning">暂无释放核实记录</p>
    <p v-if="notice" role="status">{{ notice }}</p>
    <div v-if="pending"><p>待核对的原请求 {{ pending.data.request_id }}</p>
      <button type="button" :disabled="busy" @click="submit()">按原编号重试并核对核实请求</button></div>
    <article v-for="row in rows" :id="`release-case-${row.usage.id}`" :key="row.usage.id" tabindex="-1" :data-release-use="row.usage.id">
      <h3>用卡 #{{ row.usage.id }} · {{ row.usage.server }} · {{ row.usage.gpu_identifier }}</h3>
      <p>原使用者 #{{ row.owner_id }} · 版本 {{ row.version }} · {{ row.pending ? '释放待核实' : row.verification?.qualified ? '核实通过' : '尚未标记待核实' }}</p>
      <p>联系人：{{ row.contact?.name ?? '待确认' }} · {{ row.contact?.value ?? '待确认' }}</p>
      <p>原释放（北京时间）：{{ time(row.usage.released_at) }}</p>
      <fieldset :disabled="busy || !!pending || !!warning">
        <form v-if="!row.pending || !row.history.length" @submit.prevent="submit(row, 'mark')">
          <label :for="`release-reason-${row.usage.id}`">线下反馈依据 #{{ row.usage.id }}</label>
          <textarea :id="`release-reason-${row.usage.id}`" v-model="draft(row.usage.id).reason" required></textarea>
          <button type="submit">{{ row.pending ? '接续旧待核实登记' : '标记释放待核实' }}</button>
        </form>
        <form v-if="row.pending && row.history.length" @submit.prevent="submit(row, 'verify')">
          <label :for="`release-evidence-${row.usage.id}`">核实依据 #{{ row.usage.id }}</label>
          <textarea :id="`release-evidence-${row.usage.id}`" v-model="draft(row.usage.id).evidence" required></textarea>
          <label :for="`release-task-${row.usage.id}`">任务是否结束 #{{ row.usage.id }}</label>
          <select :id="`release-task-${row.usage.id}`" v-model="draft(row.usage.id).task_finished" required>
            <option disabled value="">请选择明确结论</option><option value="yes">已确认任务结束</option><option value="no">未确认任务结束</option>
          </select>
          <label :for="`release-free-${row.usage.id}`">GPU是否腾出 #{{ row.usage.id }}</label>
          <select :id="`release-free-${row.usage.id}`" v-model="draft(row.usage.id).gpu_free" required>
            <option disabled value="">请选择明确结论</option><option value="yes">已确认GPU腾出</option><option value="no">未确认GPU腾出</option>
          </select>
          <button type="submit">保存核实依据与结论</button>
        </form>
        <button v-if="row.verification?.qualified && !row.pending && !row.usage.released_at" type="button" @click="submit(row, 'proxy')">单独代登记释放</button>
      </fieldset>
      <p v-if="row.proxy_release">代登记 #{{ row.proxy_release.id }} · 原使用者 #{{ row.proxy_release.original_user_id }} · 代办人 #{{ row.proxy_release.actor_id }} · {{ row.proxy_release.evidence }} · {{ time(row.proxy_release.released_at) }}</p>
      <details v-if="row.history.length"><summary>核实历史（{{ row.history.length }}）</summary>
        <p v-for="record in row.history" :key="record.id">核实 #{{ record.id }} · {{ record.origin === 'LEGACY_ADOPTED' ? '接续登记人' : '标记人' }} #{{ record.marked_by_id }} · {{ record.origin === 'LEGACY_ADOPTED' ? '接续登记时间' : '标记时间' }} {{ time(record.marked_at) }} · {{ record.origin === 'LEGACY_ADOPTED' ? '原标记人及原标记时间待确认；保守计算边界' : '实际待核实起点' }} {{ time(record.obstruction_from_at) }} · {{ record.reason }} · 受阻预约 {{ record.reservation_ids.join('、') || '无' }} · {{ record.completed_at ? record.qualified ? '核实通过' : '尚不合格' : '待核实' }} · 任务结束：{{ record.task_finished === null ? '待确认' : record.task_finished ? '已确认' : '未确认' }} · GPU腾出：{{ record.gpu_free === null ? '待确认' : record.gpu_free ? '已确认' : '未确认' }} · {{ record.evidence }} · 核实人 #{{ record.verified_by_id ?? '待确认' }} · 完成 {{ time(record.completed_at) }}</p>
      </details>
    </article>
  </section>
</template>
