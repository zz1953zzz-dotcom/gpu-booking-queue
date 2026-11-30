<script setup>
import { computed, onUnmounted, reactive, ref, watch } from 'vue'
import { beijingStart } from './api.js'
import { coordinationRequest, coordinationPending, rememberCoordination, forgetCoordination, coordinationPlan, coordinationFailure, coordinationReceipt } from './coordination-api.js'

const props = defineProps({ account: Object, sessionPending: Boolean })
const emit = defineEmits(['session-changed', 'changed'])
const administrator = computed(() => props.account.roles.includes('admin'))
const member = computed(() => props.account.roles.includes('member'))
const plans = ref([]), confirmations = ref([]), options = ref(null), selected = ref(null)
const error = ref(''), notice = ref(''), busy = ref(false), hidden = ref(false), uncertain = ref(false), pending = ref(null), storageBlocked = ref(false), stale = ref(false)
const conflicts = ref([])
const draft = reactive({ kind: 'RESERVATION', reason: '', adjustments: [], device_id: '', wait_ids: [], queue_token: '' })
const targetCoordinators = reactive({}), reservationChoice = ref('')
const labels = { PENDING: '待确认', DISPUTED: '争议', READY: '待最新复检', STALE: '挂起 · 队列或安排已变，须改版', APPLIED: '已生效' }
const opinions = { PENDING: '待确认', AGREE: '同意', DISAGREE: '不同意' }
let generation = 0, controller, poll, recoveryDelay = 1000, draftVersion = null, draftCoordinatorRevision = null
const devices = computed(() => options.value?.devices ?? [])
const reservations = computed(() => options.value?.reservations ?? [])
const administrators = computed(() => options.value?.administrators ?? [])
const queue = computed(() => (options.value?.queues ?? []).find((q) => q.device_id === Number(draft.device_id)))
const locked = computed(() => busy.value || uncertain.value || storageBlocked.value || stale.value || props.sessionPending || hidden.value)
const deviceName = (id) => { const d = devices.value.find((row) => row.id === id); return d ? `${d.server} · ${d.gpu_identifier}` : `GPU #${id}` }
const stamp = (value) => value ? new Intl.DateTimeFormat('zh-CN', { timeZone: 'Asia/Shanghai', dateStyle: 'short', timeStyle: 'medium', hourCycle: 'h23' }).format(new Date(value)) + (value.match(/T\d{2}:\d{2}:\d{2}(\.\d{1,6})/)?.[1] ?? '') : '待补充'
const conflictReason = (code) => ({ RESERVATION_OVERLAP: '预约时段重叠', HOLD_OVERLAP: '领取预留时段重叠', USE_OVERLAP: '用卡时段重叠', MAINTENANCE: '维护时段重叠', FAULT: '设备故障影响', BATCH_OVERLAP: '本批拟调整时段重叠' })[code] ?? '安排时段冲突'
const conflictSource = (type) => ({ reservation: '已确认预约', claimhold: '领取预留', deviceuse: '用卡记录', deviceissue: '设备维护或故障记录', proposed: '本批拟调整' })[type] ?? '相关安排'
const local = (value) => new Date(Date.parse(value) + 8 * 3600000).toISOString().slice(0, 19)
const valueText = (row) => row.start_at ? `预约 #${row.reservation_id ?? row.id} · 组员 #${row.user_id ?? row.owner_id} · ${deviceName(row.device_id)} · ${stamp(row.start_at)} — ${stamp(row.end_at)} · 最低显存 ${row.minimum_memory_gb ?? row.min_memory_gb ?? '待补充'} GB`
  : `等待 #${row.wait_id ?? row.id} · ${deviceName(row.device_id)} · 第 ${row.position ?? '待核对'} 位 · 组员 #${row.user_id ?? row.owner_id} · ${row.duration_minutes == null ? '需求时长待补充' : `${row.duration_minutes} 分钟`}${row.registered_at == null || row.sequence == null ? ' · 登记资料待补充' : ''}`

function resetDraft() {
  selected.value = null; draftVersion = null; draftCoordinatorRevision = null; reservationChoice.value = ''
  Object.assign(draft, { kind: 'RESERVATION', reason: '', adjustments: [], device_id: '', wait_ids: [], queue_token: '' })
}
function invalidate() { generation++; controller?.abort(); clearTimeout(poll); busy.value = false; plans.value = []; confirmations.value = []; options.value = null; conflicts.value = [] }
function conceal() { hidden.value = true; invalidate(); notice.value = ''; emit('session-changed') }
function clearOriginal(entry) {
  try { forgetCoordination(entry) }
  catch (failure) { storageBlocked.value = true; throw failure }
}
async function run(action, reconciling = false) {
  if (props.sessionPending || busy.value || hidden.value) return
  const gen = generation, accountId = props.account.id, session = props.account.deviceSession
  controller = new AbortController(); busy.value = true; error.value = ''; conflicts.value = []
  const current = () => gen === generation && accountId === props.account.id && session === props.account.deviceSession
  try { await action({ accountId, deviceSession: session, signal: controller.signal }, current) }
  catch (failure) {
    if (!current()) return
    if (['AUTH_REQUIRED', 'SESSION_EXPIRED', 'FORBIDDEN', 'SESSION_CHANGED', 'CSRF_FAILED'].includes(failure.code)) { conceal(); return }
    error.value = failure.message
    if (failure.code === 'ARRANGEMENT_CONFLICT' && failure.status === 409) conflicts.value = failure.payload.conflicts
    if (['STALE_VERSION', 'STALE_DECISION', 'STALE_COORDINATOR', 'STALE_QUEUE', 'STALE_RESERVATION'].includes(failure.code)) stale.value = true
    if (pending.value && (!failure.status || failure.status >= 500 || failure.code === 'RESPONSE_UNREADABLE')) {
      uncertain.value = true; error.value = '协调结果尚未确认。输入和原请求编号已保留，请查回或按原编号重试。'
      if (failure.code !== 'RESPONSE_UNREADABLE' && (reconciling || pending.value.path.endsWith('/execute'))) {
        schedule(recoveryDelay); recoveryDelay = Math.min(recoveryDelay * 2, 10000)
      }
    } else if (pending.value && (!reconciling || failure.payload?.request_id === pending.value.data.request_id)) {
      const original = pending.value
      try { clearOriginal(original); clearTimeout(poll); pending.value = null; uncertain.value = false }
      catch (storageFailure) { storageBlocked.value = true; error.value = storageFailure.message }
    }
  } finally { if (current()) busy.value = false }
}
async function lists(opts, current) {
  const adminData = administrator.value ? await coordinationRequest('plans', opts) : null
  const memberData = member.value ? await coordinationRequest('confirmations', opts) : null
  const builder = administrator.value ? await coordinationRequest('options', opts) : null
  if (!current()) return
  if (builder && (!Array.isArray(builder.devices) || !Array.isArray(builder.reservations) || !Array.isArray(builder.queues) || !Array.isArray(builder.administrators))) throw coordinationFailure()
  plans.value = adminData?.plans ?? []; confirmations.value = memberData?.plans ?? []; options.value = builder
  for (const plan of plans.value) if (plan.coordinator_id === Number(targetCoordinators[plan.id]) || plan.current_version.affected_user_ids.includes(Number(targetCoordinators[plan.id]))) delete targetCoordinators[plan.id]
}
async function refresh() { await run(async (opts, current) => { if (storageBlocked.value) restore(); await lists(opts, current); if (current()) stale.value = false }) }
async function recheckStorage() {
  if (busy.value || props.sessionPending || hidden.value) return
  restore()
  if (!storageBlocked.value && pending.value) await recover(false)
}
function restore() {
  try {
    pending.value = coordinationPending(props.account.id)[0] ?? null; uncertain.value = !!pending.value; storageBlocked.value = false
    const entry = pending.value
    if (entry && (entry.path === 'plans' || entry.path.endsWith('/versions'))) {
      const data = entry.data
      const restored = { kind: data.kind, reason: data.reason, adjustments: [], device_id: '', wait_ids: [], queue_token: '' }
      if (data.kind === 'RESERVATION') restored.adjustments = data.adjustments.map((row) => ({ ...row,
        start_display: local(row.start_at), end_display: local(row.end_at), original_start: row.start_at, original_end: row.end_at }))
      else Object.assign(restored, { device_id: data.device_id, wait_ids: [...data.wait_ids], queue_token: data.queue_token })
      Object.assign(draft, restored)
      selected.value = entry.path === 'plans' ? null : Number(entry.path.split('/')[1])
      draftVersion = data.expected_version ?? null
    }
    if (entry?.path.endsWith('/execute')) schedule()
  }
  catch (failure) { storageBlocked.value = true; error.value = failure.message }
}
function edit(plan) {
  if (locked.value) return
  const replacement = { kind: plan.kind, reason: plan.current_version.reason, adjustments: [], device_id: '', wait_ids: [], queue_token: '' }
  const after = plan.current_version.after
  if (plan.kind === 'RESERVATION') {
    if (after.some((row) => !reservations.value.some((r) => r.reservation_id === row.reservation_id))) {
      error.value = '原预约已不可改排，请重新选择当前有效预约。'; return
    }
    replacement.adjustments = after.map((row) => {
      const current = reservations.value.find((r) => r.reservation_id === row.reservation_id)
      return { ...row, reservation_id: row.reservation_id, expected_version: current.expected_version,
        minimum_memory_gb: current.minimum_memory_gb ?? row.minimum_memory_gb ?? '',
        start_display: local(row.start_at), end_display: local(row.end_at), original_start: row.start_at, original_end: row.end_at }
    })
  } else {
    replacement.device_id = plan.current_version.device_id ?? after[0]?.device_id ?? ''
    // Explicit revision reloads the current full queue; old confirmations are never copied.
    const q = (options.value?.queues ?? []).find((q) => q.device_id === Number(replacement.device_id))
    replacement.wait_ids = (q?.waits ?? []).filter((w) => ['WAITING', 'AFFECTED'].includes(w.status)).map((w) => w.wait_id)
    replacement.queue_token = q?.queue_token ?? ''
  }
  Object.assign(draft, replacement)
  selected.value = plan.id; draftVersion = plan.current_version.number; draftCoordinatorRevision = plan.coordinator_revision
  notice.value = `正在编辑方案 ${plan.id} 第 ${draftVersion} 版；保存将产生新版并重新逐人确认。`
}
function selectQueue() {
  const q = queue.value
  draft.wait_ids = (q?.waits ?? []).filter((w) => ['WAITING', 'AFFECTED'].includes(w.status)).map((w) => w.wait_id)
  draft.queue_token = q?.queue_token ?? ''
}
function move(index, delta) {
  if (locked.value || index + delta < 0 || index + delta >= draft.wait_ids.length) return
  const values = [...draft.wait_ids]; [values[index], values[index + delta]] = [values[index + delta], values[index]]; draft.wait_ids = values
}
function addReservation() {
  const r = reservations.value.find((row) => row.reservation_id === Number(reservationChoice.value))
  if (!r || draft.adjustments.some((row) => row.reservation_id === r.reservation_id)) return
  draft.adjustments.push({ reservation_id: r.reservation_id, expected_version: r.expected_version, device_id: r.device_id,
    minimum_memory_gb: r.minimum_memory_gb ?? r.min_memory_gb ?? '', start_display: local(r.start_at), end_display: local(r.end_at), original_start: r.start_at, original_end: r.end_at })
}
function body() {
  if (draft.kind === 'WAIT_ORDER') return { kind: draft.kind, reason: draft.reason, device_id: Number(draft.device_id), wait_ids: [...draft.wait_ids], queue_token: draft.queue_token }
  return { kind: draft.kind, reason: draft.reason, adjustments: draft.adjustments.map((r) => ({ reservation_id: r.reservation_id,
    expected_version: r.expected_version, device_id: Number(r.device_id), minimum_memory_gb: r.minimum_memory_gb === '' ? null : String(r.minimum_memory_gb),
    start_at: r.start_display === local(r.original_start) ? r.original_start : beijingStart(r.start_display),
    end_at: r.end_display === local(r.original_end) ? r.original_end : beijingStart(r.end_display) })) }
}
function accept(reply) {
  if (reply.code === 'PROCESSING') { uncertain.value = true; notice.value = '协调执行处理中，尚未确认。'; schedule(); return }
  if (!coordinationPlan(reply.plan)) throw coordinationFailure()
  notice.value = reply.message
  const savedDraft = pending.value.path === 'plans' || pending.value.path.endsWith('/versions')
  clearOriginal(pending.value); clearTimeout(poll); pending.value = null; uncertain.value = false; recoveryDelay = 1000
  if (savedDraft) resetDraft()
  restore()
  emit('changed')
}
function schedule(delay = 1000) { clearTimeout(poll); poll = setTimeout(() => { if (!busy.value && pending.value && !props.sessionPending && !hidden.value) void recover(false); else if (pending.value) schedule(delay) }, delay) }
async function submit(path, data) {
  if (locked.value) return
  await run(async (opts, current) => {
    const entry = { account_id: opts.accountId, path, data: { ...data, request_id: crypto.randomUUID() } }
    rememberCoordination(entry); pending.value = entry; uncertain.value = true
    const reply = await coordinationRequest(path, { ...opts, data: entry.data })
    if (!current()) return
    accept(reply); await lists(opts, current)
  })
}
async function recover(retry) {
  if (!pending.value || storageBlocked.value) return
  await run(async (opts, current) => {
    const entry = pending.value
    if (retry) {
      const result = await coordinationRequest(entry.path, { ...opts, data: entry.data })
      if (current()) { accept(result); await lists(opts, current) }
    } else {
      const receipt = await coordinationRequest(`requests/${entry.data.request_id}`, opts)
      if (!current()) return
      coordinationReceipt(receipt, entry)
      recoveryDelay = 1000
      if (receipt.http_status === 202) { if (receipt.result.request_id !== entry.data.request_id || receipt.result.code !== 'PROCESSING') throw coordinationFailure(); notice.value = '协调执行处理中，尚未确认。'; schedule(); return }
      if (receipt.http_status >= 400) {
        if (['STALE_VERSION', 'STALE_DECISION', 'STALE_COORDINATOR', 'STALE_QUEUE', 'STALE_RESERVATION'].includes(receipt.result.code)) stale.value = true
        error.value = receipt.result.message; conflicts.value = receipt.result.conflicts ?? []; clearOriginal(entry); clearTimeout(poll); pending.value = null; uncertain.value = false; restore(); await lists(opts, current)
      } else { if (receipt.result.request_id !== entry.data.request_id) throw coordinationFailure(); accept(receipt.result); await lists(opts, current) }
    }
  }, true)
}
function decide(plan, decision) {
  const own = plan.current_version.decisions.find((d) => d.user_id === props.account.id)
  if (!own) return
  void submit(`confirmations/${plan.id}/decision`, { expected_version: plan.current_version.number, expected_decision_revision: own.revision, decision })
}
watch(() => [props.account.id, props.account.deviceSession, props.sessionPending], (next, previous) => {
  invalidate()
  if (!previous || next[0] !== previous[0] || next[1] !== previous[1]) { resetDraft(); Object.keys(targetCoordinators).forEach((key) => delete targetCoordinators[key]); pending.value = null; notice.value = ''; stale.value = false }
  if (!props.sessionPending) { hidden.value = false; restore(); void refresh() }
}, { immediate: true, flush: 'sync' })
onUnmounted(invalidate)
</script>

<template>
  <section class="coordination-panel" aria-labelledby="coordination-title">
    <h2 id="coordination-title">安排协调与本人确认</h2>
    <p>未生效方案不改变预约或有效队列。时间为北京时间；改版后须重新逐人确认。</p>
    <p v-if="sessionPending || hidden" role="status">正在核对当前登录账号…</p>
    <template v-else>
      <button type="button" :disabled="busy" @click="refresh">刷新协调方案</button>
      <p v-if="error" role="alert" class="error">{{ error }}</p>
      <ul v-if="conflicts.length" aria-label="协调冲突详情"><li v-for="(conflict, index) in conflicts" :key="index">预约 #{{ conflict.reservation_id }} · {{ conflictReason(conflict.code) }} · 来源 {{ conflictSource(conflict.source.type) }} #{{ conflict.source.id ?? '无编号' }} · {{ deviceName(conflict.source.device_id) }} · 交集（北京时间）{{ stamp(conflict.overlap.start_at) }} — {{ stamp(conflict.overlap.end_at) }}</li></ul>
      <button v-if="storageBlocked" type="button" :disabled="busy" @click="recheckStorage">重新检查存储并核对原结果</button>
      <p v-if="notice" role="status">{{ notice }}</p>
      <p v-if="stale">请先刷新协调方案并重新核对当前版本。原输入保留，不能自动覆盖新版。</p>
      <div v-if="pending" class="pending">
        <p>待核对的协调原请求 {{ pending.data.request_id }}</p>
        <button type="button" :disabled="busy || storageBlocked" @click="recover(false)">查回协调原结果</button>
        <button type="button" :disabled="busy || storageBlocked" @click="recover(true)">按原编号重试协调请求</button>
      </div>
      <template v-if="administrator">
        <h3>管理员协调方案</h3>
        <button type="button" :disabled="locked" @click="resetDraft">新建协调方案</button>
        <form aria-label="安排协调方案" @submit.prevent="submit(selected ? `plans/${selected}/versions` : 'plans', { ...body(), ...(selected ? { expected_version: draftVersion } : {}) })">
          <fieldset :disabled="locked">
            <legend>{{ selected ? `改版方案 ${selected}` : '新方案' }}</legend>
            <label>协调类型<select aria-label="协调类型" v-model="draft.kind" :disabled="!!selected"><option value="RESERVATION">预约改排</option><option value="WAIT_ORDER">等待改序</option></select></label>
            <label>调整原因<textarea aria-label="调整原因" v-model="draft.reason" required maxlength="2000" /></label>
            <template v-if="draft.kind === 'RESERVATION'">
              <label>选择原预约<select aria-label="选择原预约" v-model="reservationChoice"><option value="">请选择预约</option><option v-for="r in reservations" :key="r.reservation_id" :value="r.reservation_id">预约 #{{ r.reservation_id }} · 组员 #{{ r.user_id }} · {{ deviceName(r.device_id) }} · {{ stamp(r.start_at) }}</option></select></label>
              <button type="button" @click="addReservation">加入本次改排</button>
              <div v-for="(row, index) in draft.adjustments" :key="row.reservation_id" :data-coordination-adjustment="row.reservation_id">
                <p>预约 #{{ row.reservation_id }} · 原版本 {{ row.expected_version }}</p>
                <label>目标GPU #{{ row.reservation_id }}<select :aria-label="`目标GPU #${row.reservation_id}`" v-model="row.device_id"><option v-for="d in devices" :key="d.id" :value="d.id">{{ d.server }} · {{ d.gpu_identifier }}</option></select></label>
                <label>新开始 #{{ row.reservation_id }}<input :aria-label="`新开始 #${row.reservation_id}`" v-model="row.start_display" type="datetime-local" step="1" required></label>
                <label>新结束 #{{ row.reservation_id }}<input :aria-label="`新结束 #${row.reservation_id}`" v-model="row.end_display" type="datetime-local" step="1" required></label>
                <label>最低显存GB #{{ row.reservation_id }}<input :aria-label="`最低显存GB #${row.reservation_id}`" v-model="row.minimum_memory_gb" type="text" inputmode="decimal" min="0" required :readonly="(reservations.find(r => r.reservation_id === row.reservation_id)?.minimum_memory_gb) != null"></label>
                <button type="button" @click="draft.adjustments.splice(index, 1)">移除此预约 #{{ row.reservation_id }}</button>
              </div>
            </template>
            <template v-else>
              <label>改序GPU<select aria-label="改序GPU" v-model="draft.device_id" @change="selectQueue"><option value="">请选择GPU</option><option v-for="q in options?.queues ?? []" :key="q.device_id" :value="q.device_id">{{ deviceName(q.device_id) }}</option></select></label>
              <p>完整当前可改队列；新成员或状态变化会挂起旧版，须刷新并改版。</p>
              <p v-if="queue?.waits.some(w => ['READY', 'PROCESSING'].includes(w.status))">已发布的待领取或处理中资格保留，不参与本次改序。</p>
              <ol><li v-for="(waitId, index) in draft.wait_ids" :key="waitId" :data-coordination-wait="waitId">{{ valueText((queue?.waits ?? []).find(w => w.wait_id === waitId) ?? { wait_id: waitId }) }}
                <button type="button" :disabled="index === 0" @click="move(index, -1)">上移等待 #{{ waitId }}</button><button type="button" :disabled="index === draft.wait_ids.length - 1" @click="move(index, 1)">下移等待 #{{ waitId }}</button>
              </li></ol>
            </template>
            <button type="submit">{{ selected ? '保存协调新版' : '保存协调方案' }}</button>
          </fieldset>
        </form>
        <article v-for="plan in plans" :key="plan.id" :data-coordination-plan="plan.id">
          <h4>方案 {{ plan.id }} · 第 {{ plan.current_version.number }} 版 · {{ labels[plan.status] }}</h4>
          <p>原因：{{ plan.current_version.reason }} · 协调人 #{{ plan.coordinator_id }}</p>
          <p>原安排</p><ol><li v-for="(row, index) in plan.current_version.before" :key="index">{{ valueText(row) }}</li></ol>
          <p>拟调整</p><ol><li v-for="(row, index) in plan.current_version.after" :key="index">{{ valueText(row) }}</li></ol>
          <p v-for="d in plan.current_version.decisions" :key="d.user_id">组员 #{{ d.user_id }}：{{ opinions[d.decision] }} · 意见序号 {{ d.revision }}</p>
          <details><summary>版本及意见历史</summary>
            <section v-for="version in plan.history" :key="version.id" :aria-label="`历史版本 ${version.number}`">
              <h5>第 {{ version.number }} 版 · {{ stamp(version.created_at) }}</h5><p>调整原因：{{ version.reason }}</p>
              <p>原安排</p><ol><li v-for="(row, index) in version.before" :key="index">{{ valueText(row) }}</li></ol>
              <p>拟调整</p><ol><li v-for="(row, index) in version.after" :key="index">{{ valueText(row) }}</li></ol>
              <div v-for="decision in version.decisions" :key="decision.user_id"><p>组员 #{{ decision.user_id }}：{{ opinions[decision.decision] }} · 意见序号 {{ decision.revision }}</p>
                <ul><li v-for="opinion in decision.history" :key="opinion.revision">意见序号 {{ opinion.revision }}：{{ opinions[opinion.decision] }} · {{ stamp(opinion.created_at) }}</li></ul>
              </div>
            </section>
          </details>
          <section v-if="plan.transfers?.length" aria-label="协调人转交记录"><h5>协调人转交记录</h5><ol><li v-for="transfer in plan.transfers" :key="transfer.revision">责任版本 {{ transfer.revision }} · 原协调人 #{{ transfer.previous_id }} → 承接协调人 #{{ transfer.coordinator_id }} · 办理人 #{{ transfer.actor_id }}</li></ol></section>
          <fieldset :disabled="locked || plan.status === 'APPLIED'">
            <button type="button" @click="edit(plan)">改版此方案</button>
            <label>承接协调人 #{{ plan.id }}<select :aria-label="`承接协调人 #${plan.id}`" v-model="targetCoordinators[plan.id]"><option value="">选择其他管理员</option><option v-for="a in administrators.filter(a => a.id !== plan.coordinator_id && !plan.current_version.affected_user_ids.includes(a.id))" :key="a.id" :value="a.id">{{ a.username }} #{{ a.id }}</option></select></label>
            <button type="button" :disabled="!targetCoordinators[plan.id]" @click="submit(`plans/${plan.id}/transfer`, { expected_version: plan.current_version.number, expected_coordinator_revision: plan.coordinator_revision, coordinator_id: Number(targetCoordinators[plan.id]) })">转交协调</button>
            <button type="button" :disabled="plan.status !== 'READY'" @click="submit(`plans/${plan.id}/execute`, { expected_version: plan.current_version.number, expected_coordinator_revision: plan.coordinator_revision })">复检并执行当前版</button>
          </fieldset>
        </article>
      </template>
      <template v-if="member">
        <h3>本人的安排调整确认</h3>
        <p v-if="!confirmations.length">当前无本人相关的协调方案。</p>
        <article v-for="plan in confirmations" :key="plan.id" :data-coordination-confirmation="plan.id">
          <h4>方案 {{ plan.id }} · 第 {{ plan.current_version.number }} 版 · {{ labels[plan.status] }}</h4>
          <p>原因：{{ plan.current_version.reason }}</p>
          <p>本人原安排</p><ol><li v-for="(row, index) in plan.current_version.before" :key="index">{{ valueText(row) }}</li></ol>
          <p>本人拟调整</p><ol><li v-for="(row, index) in plan.current_version.after" :key="index">{{ valueText(row) }}</li></ol>
          <p v-for="d in plan.current_version.decisions" :key="d.user_id">本人意见：{{ opinions[d.decision] }} · 意见序号 {{ d.revision }}</p>
          <fieldset :disabled="locked || ['STALE', 'APPLIED'].includes(plan.status)">
            <legend>核对当前版本人调整</legend>
            <button type="button" @click="decide(plan, 'AGREE')">同意当前版安排</button>
            <button type="button" @click="decide(plan, 'DISAGREE')">不同意当前版安排</button>
            <button type="button" @click="decide(plan, 'PENDING')">撤回安排意见</button>
          </fieldset>
        </article>
      </template>
    </template>
  </section>
</template>

<style scoped>
.coordination-panel { width: min(100%, 52rem); margin-top: 1.5rem; padding: 1.5rem; border: 1px solid var(--line); border-radius: 1rem; background: var(--surface); overflow-wrap: anywhere; }
article, form, .pending { margin-block: 1rem; padding: 1rem; border: 1px solid var(--line); border-radius: .45rem; }
label { display: block; margin-block: .6rem; } label input, label select, label textarea { display: block; width: 100%; max-width: 32rem; }
fieldset { min-width: 0; border: 0; padding: 0; } button { margin: .25rem; } pre { white-space: pre-wrap; }
</style>
