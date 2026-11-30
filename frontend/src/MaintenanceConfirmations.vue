<script setup>
import { onUnmounted, ref, watch } from 'vue'
import { maintenanceRequest } from './api.js'
const props = defineProps({ accountId: Number, sessionPending: Boolean })
const emit = defineEmits(['session-changed'])
const plans = ref([]), error = ref(''), busy = ref(false), stale = ref(false)
let generation = 0, controller, pendingDecision = false
const labels = { ACTIVE: '已生效', DISPUTED: '挂起 · 争议', PENDING: '挂起 · 待确认', READY: '挂起 · 待复检' }
const opinions = { PENDING: '待确认', AGREE: '同意', DISAGREE: '不同意' }
const format = (v) => new Intl.DateTimeFormat('zh-CN', { timeZone: 'Asia/Shanghai', dateStyle: 'short', timeStyle: 'medium', hourCycle: 'h23' }).format(new Date(v))
const period = (v) => `${format(v.start_at)} — ${format(v.end_at)}`
const label = (d) => `${d.server} · ${d.gpu_identifier}`
function invalidate() { if (pendingDecision) stale.value = true; generation++; controller?.abort(); plans.value = []; busy.value = false; error.value = '' }
async function run(action) {
  if (props.sessionPending || busy.value) return
  const gen = generation, accountId = props.accountId
  controller = new AbortController(); busy.value = true; error.value = ''
  try { await action({ accountId, signal: controller.signal }, () => gen === generation && accountId === props.accountId) }
  catch (failure) {
    if (gen !== generation) return
    if (['AUTH_REQUIRED', 'SESSION_EXPIRED', 'FORBIDDEN', 'SESSION_CHANGED', 'CSRF_FAILED'].includes(failure.code)) {
      invalidate(); emit('session-changed')
    } else {
      const unknown = ['NETWORK_ERROR', 'RESPONSE_UNREADABLE', 'COORDINATION_UNAVAILABLE'].includes(failure.code) || failure.status >= 500
      error.value = unknown ? '意见结果尚未确认，请刷新本人确认后核对最新意见。' : failure.message
      if (unknown) stale.value = true
      if (['STALE_VERSION', 'STALE_DECISION', 'PLAN_ALREADY_ACTIVE'].includes(failure.code)) stale.value = true
    }
  } finally { if (gen === generation) { busy.value = false; pendingDecision = false } }
}
async function load() {
  await run(async (options, current) => {
    const reply = await maintenanceRequest('confirmations', options)
    if (current()) { plans.value = reply.plans; stale.value = false }
  })
}
async function decide(plan, value) {
  if (stale.value) return
  await run(async (options, current) => {
    pendingDecision = true
    const own = plan.current.decisions.find((d) => d.member_id === props.accountId)
    const reply = await maintenanceRequest(`confirmations/${plan.id}/decision`, { ...options,
      data: { expected_version: plan.current.version, decision_revision: own.decision_revision, decision: value } })
    if (current()) plans.value = plans.value.map((p) => p.id === reply.id ? reply : p)
  })
}
watch(() => [props.accountId, props.sessionPending], () => {
  invalidate(); if (!props.sessionPending) void load()
}, { immediate: true, flush: 'sync' })
onUnmounted(invalidate)
</script>

<template>
  <section class="maintenance-confirmations" aria-labelledby="confirmations-title">
    <h2 id="confirmations-title">本人的维护调整确认</h2>
    <p>一次意见覆盖当前版本人全部拟调整。生效前可修改或撤回；新版须重新核对。时间均为北京时间。</p>
    <p v-if="sessionPending" role="status">正在核对登录身份…</p>
    <template v-else>
      <button type="button" :disabled="busy" @click="load">刷新本人确认</button>
      <p v-if="error" role="alert" class="error">{{ error }}</p>
      <p v-if="stale">请刷新查看当前版和最新意见，再明确重新提交。</p>
      <p v-if="!plans.length && !busy">当前无本人待核对的拟调整。</p>
      <article v-for="plan in plans" :key="plan.id">
        <h3>方案 {{ plan.id }} · 第 {{ plan.current.version }} 版 · {{ labels[plan.status] }}</h3>
        <p>维护：{{ label(plan.current.device) }} · {{ period(plan.current) }}</p>
        <p>原因：{{ plan.current.reason }}</p>
        <div v-for="r in plan.current.adjustments" :key="r.reservation_id">
          <p>本人预约 {{ r.reservation_id }} · 原版本 {{ r.original_version }}</p>
          <p>原安排：{{ label(r.before.device) }} · {{ period(r.before) }}</p>
          <p>拟调整：{{ label(r.after.device) }} · {{ period(r.after) }} · 最低显存 {{ r.after.min_memory_gb }} GB</p>
        </div>
        <p v-for="d in plan.current.decisions" :key="d.member_id">本人意见：{{ opinions[d.decision] }} · 意见序号 {{ d.decision_revision }}</p>
        <fieldset :disabled="busy || stale || plan.status === 'ACTIVE'">
          <legend>核对当前版全部本人调整后提交</legend>
          <button type="button" @click="decide(plan, 'AGREE')">同意当前版本人调整</button>
          <button type="button" @click="decide(plan, 'DISAGREE')">不同意</button>
          <button type="button" @click="decide(plan, 'PENDING')">撤回意见，恢复待确认</button>
        </fieldset>
      </article>
      <p v-if="busy" role="status">正在核对本人确认…</p>
    </template>
  </section>
</template>
<style scoped>
.maintenance-confirmations { width: min(100%, 44rem); margin-top: 1.5rem; padding: 1.5rem; border: 1px solid var(--line); border-radius: 1rem; background: var(--surface); overflow-wrap: anywhere; }
article { margin-block: 1rem; padding: 1rem; border: 1px solid var(--line); border-radius: .45rem; }
fieldset { display: flex; flex-wrap: wrap; gap: .4rem; border: 0; padding: 0; min-width: 0; } legend { margin-bottom: .5rem; }
</style>
