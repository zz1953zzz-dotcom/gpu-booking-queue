<script setup>
import { computed, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { acceptOriginalApplication, queryOriginalApplication, retryOriginalApplication, readApplicationCache } from './api.js'
import ApplicationRejectionDetails from './ApplicationRejectionDetails.vue'

const props = defineProps({ accountId: { type: Number, required: true }, sessionPending: Boolean })
const emit = defineEmits(['session-changed', 'settled'])
const entries = ref([])
const states = reactive({})
const cacheWarning = ref('')
const queued = new Map()
let mounted = true
let verifying = false
let epoch = 0
let controller = new AbortController()
const clock = new Intl.DateTimeFormat('zh-CN', { timeZone: 'Asia/Shanghai', dateStyle: 'medium', timeStyle: 'medium' })
const time = (value) => value ? clock.format(new Date(value)) : '待确认'
const displayed = computed(() => [...entries.value, ...Object.values(states).filter((state) => state.result
  && !entries.value.some((entry) => entry.request_id === state.data.request_id)).map((state) => state.data)])

function refresh(event) {
  if (!mounted) return
  if (event?.type === 'storage' && event.newValue === null && event.oldValue
    && ['scheduled', 'immediate'].some((kind) => event.key?.startsWith(`gpu:${kind}-application:${props.accountId}:`))) {
    try {
      const data = JSON.parse(event.oldValue)
      if (event.key.endsWith(`:${data.request_id}`)) queued.set(data.request_id, data)
    } catch { /* Only validated original results can refresh current facts. */ }
  }
  if (props.sessionPending || verifying) return
  const cache = readApplicationCache(props.accountId)
  entries.value = cache.entries
  cacheWarning.value = cache.warning
  drain()
}

function drain() {
  if (!mounted || props.sessionPending || verifying) return
  for (const [id, data] of queued) {
    if (states[id]?.busy) continue
    queued.delete(id)
    void act(data, 'query')
  }
}

function sessionChanged() {
  verifying = true
  epoch++
  controller.abort()
  controller = new AbortController()
  entries.value = []
  for (const key of Object.keys(states)) delete states[key]
  emit('session-changed', (accountId) => {
    if (mounted && accountId === props.accountId) {
      verifying = false
      refresh()
    }
    else queued.clear()
  })
}

async function act(data, operation) {
  if (props.sessionPending || states[data.request_id]?.busy) return
  const run = epoch
  const accountId = props.accountId
  states[data.request_id] = { ...states[data.request_id], busy: true, error: '', data }
  const state = states[data.request_id]
  try {
    const reply = operation === 'query'
      ? await queryOriginalApplication(accountId, data, controller.signal)
      : await retryOriginalApplication(accountId, data, controller.signal, operation === 'resend', state.record)
    if (!mounted || accountId !== props.accountId) return
    if (run !== epoch || props.sessionPending) {
      queued.set(data.request_id, data)
      return
    }
    state.notFound = false
    if (operation === 'query') {
      state.record = reply
      state.result = reply.result
      state.pending = reply.status === 'PROCESSING'
    } else {
      state.result = reply.code === 'APPLICATION_PENDING' ? null : reply
      state.pending = reply.code === 'APPLICATION_PENDING'
      if (state.pending) state.record = { ...state.record, sequence: reply.sequence,
        start_at: reply.start_at, end_at: reply.end_at }
    }
    if (state.result) {
      acceptOriginalApplication(accountId, data, state.result)
      emit('settled', { request_id: data.request_id, result: state.result })
    }
  } catch (failure) {
    if (!mounted || accountId !== props.accountId) return
    if (run !== epoch || props.sessionPending) {
      queued.set(data.request_id, data)
      return
    }
    if (['AUTH_REQUIRED', 'SESSION_EXPIRED', 'SESSION_CHANGED', 'FORBIDDEN', 'CSRF_FAILED'].includes(failure.code)) {
      queued.set(data.request_id, data)
      sessionChanged()
      return
    }
    state.notFound = failure.code === 'APPLICATION_NOT_FOUND' && failure.status === 404
    state.error = state.notFound ? '未找到服务器原记录，结果仍未知。可用原编号和原参数重新发送。' : failure.message
  } finally {
    if (mounted && run === epoch) state.busy = false
    if (mounted) drain()
  }
}

watch(() => props.sessionPending, (pending) => {
  for (const state of Object.values(states)) if (state.busy) queued.set(state.data.request_id, state.data)
  epoch++
  controller.abort()
  controller = new AbortController()
  for (const state of Object.values(states)) state.busy = false
  if (!pending) refresh()
}, { flush: 'sync' })
onMounted(() => {
  refresh()
  window.addEventListener('storage', refresh)
  window.addEventListener('gpu-applications-changed', refresh)
})
onBeforeUnmount(() => {
  mounted = false
  epoch++
  controller.abort()
  queued.clear()
  window.removeEventListener('storage', refresh)
  window.removeEventListener('gpu-applications-changed', refresh)
})
</script>

<template>
  <section v-show="!sessionPending" class="recovery-panel" aria-labelledby="recovery-title">
    <h2 id="recovery-title">原申请查询与重试</h2>
    <p v-if="cacheWarning" class="error" role="alert">{{ cacheWarning }}</p>
    <button v-if="cacheWarning" type="button" @click="refresh">重读原申请记录</button>
    <p v-if="!displayed.length && !cacheWarning">暂无未确认申请</p>
    <article v-for="data in displayed" :key="data.request_id" class="recovery-request">
      <h3>{{ data.start_mode === 'scheduled' ? '提前预约' : '立即使用' }} · GPU #{{ data.device_id }}</h3>
      <p>原请求编号 {{ data.request_id }}</p>
      <p>原参数：最低显存 {{ data.min_memory_gb }} GB · {{ data.duration_minutes }} 分钟
        <template v-if="data.start_at"> · {{ time(data.start_at) }}（北京时间）</template>
      </p>
      <template v-if="states[data.request_id]?.record?.sequence">
        <p>原顺位 {{ states[data.request_id].record.sequence }}</p>
        <p v-if="states[data.request_id].record.start_at">原时段（北京时间）
          {{ time(states[data.request_id].record.start_at) }} – {{ time(states[data.request_id].record.end_at) }}</p>
      </template>
      <p v-if="states[data.request_id]?.pending" role="status">处理中，请查询原申请；不会另发新申请。</p>
      <p v-else-if="!states[data.request_id]?.result">结果尚未确认，编号与原参数已保留。</p>
      <div v-if="states[data.request_id]?.result" role="status">
        <p>原结果：{{ states[data.request_id].result.message }}</p>
        <ApplicationRejectionDetails :result="states[data.request_id].result"
          :format-period="(period) => `${time(period.start_at)} – ${time(period.end_at)}`"
          :device-label="`GPU #${data.device_id}`" :duration="data.duration_minutes"
          :device-id="data.device_id" :account-id="accountId" :session-pending="sessionPending"
          @session-changed="(callback) => emit('session-changed', callback)" />
        <template v-for="kind in ['reservation', 'usage']" :key="kind">
          <template v-if="states[data.request_id].result[kind]">
            <p>{{ kind === 'reservation' ? '预约编号' : '用卡编号' }} {{ states[data.request_id].result[kind].id }}</p>
            <p>原确认时段（北京时间）{{ time(states[data.request_id].result[kind].start_at) }} –
              {{ time(states[data.request_id].result[kind].end_at) }}</p>
          </template>
        </template>
        <p>当前状态请查看已刷新的「我的预约」或「我的用卡」。</p>
      </div>
      <p v-if="states[data.request_id]?.error" class="error" role="alert">{{ states[data.request_id].error }}</p>
      <div v-if="!states[data.request_id]?.result" class="recovery-actions">
        <button :disabled="sessionPending || states[data.request_id]?.busy" @click="act(data, 'query')">查询原申请</button>
        <button :disabled="sessionPending || states[data.request_id]?.busy" @click="act(data, 'retry')">原编号重试</button>
        <button v-if="states[data.request_id]?.notFound" :disabled="sessionPending || states[data.request_id]?.busy"
          @click="act(data, 'resend')">用原编号重新发送</button>
      </div>
    </article>
  </section>
</template>

<style scoped>
.recovery-panel { padding: 1.25rem; margin-top: 1rem; border: 1px solid var(--line); border-radius: .5rem; background: var(--surface); }
.recovery-request { padding-block: .75rem; border-top: 1px solid var(--line); overflow-wrap: anywhere; }
.recovery-actions { display: flex; flex-wrap: wrap; gap: .5rem; }
.recovery-actions button { width: auto; }
</style>
